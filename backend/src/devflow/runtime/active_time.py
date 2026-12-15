"""Cumulative active intervals measured only by their original monotonic owner."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
import json
import sqlite3
import threading
import time
from typing import Any, cast
from uuid import uuid4

from contracts.validation import loads
from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.runtime.scheduler import RunScheduler


_NS = 1_000_000_000
_MAX = 9_223_372_036_854_775_807
_VERSION_MAX = 9_007_199_254_740_991
_MODE = "monotonic.v1"
_HISTORY = (
    "graph_segments", "model_steps", "model_attempts", "tool_calls", "human_proposals",
    "approvals", "question_proposals", "questions", "input_applications", "context_assemblies",
    "generic_context_assemblies", "agent_context_snapshots", "agent_context_bindings",
    "agent_role_requests", "agent_decisions", "agent_plans", "agent_replans",
    "agent_completion_candidates", "agent_loop_events", "change_sets", "pause_confirmations",
)


@dataclass
class _RunAnchors:
    transaction_id: str
    original: tuple[str, int] | None
    current: tuple[str, int] | None


class RunActiveTime:
    def __init__(self, scheduler: RunScheduler, *, monotonic_ns: Callable[[], int] = time.monotonic_ns) -> None:
        self.scheduler, self.database, self._clock = scheduler, scheduler.database, monotonic_ns
        self._owner_token = uuid4().hex
        self._anchors: dict[str, _RunAnchors] = {}
        self._last_read: dict[GraphIdentity, int] = {}
        self._lock = threading.RLock()

    def _run(self, tx: SqliteUnitOfWork, identity: GraphIdentity, *, claim: bool) -> sqlite3.Row:
        encode_graph_document(identity)
        self.scheduler.lease.require_held()
        if self.scheduler.owner is not None:
            self.scheduler.owner.require_current(tx)
        run = tx.execute("SELECT r.*,c.graph_version,c.state_schema_version,c.budget_limits FROM runs r "
            "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)).fetchone()
        if run is None or (run["graph_thread_id"], run["execution_epoch"], run["worker_id"],
                run["graph_version"], run["state_schema_version"]) != (identity.graph_thread_id, identity.execution_epoch,
                self.scheduler.worker_id, identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("ACTIVE_TIME_IDENTITY_CONFLICT")
        if claim and tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                (identity.run_id, run["workspace_id"])).fetchone() is None:
            raise AdmissionDenied("WORKSPACE_CLAIM_REQUIRED")
        return cast(sqlite3.Row, run)

    def _state(self, tx: SqliteUnitOfWork, identity: GraphIdentity, *, required: bool = True) -> sqlite3.Row | None:
        row = tx.execute("SELECT * FROM active_time_runs WHERE run_id=?", (identity.run_id,)).fetchone()
        if row is None:
            if required:
                raise AdmissionDenied("ACTIVE_TIME_NOT_CONFIGURED")
            return None
        if row["mode"] != _MODE:
            raise AdmissionDenied("ACTIVE_TIME_MODE_CONFLICT")
        if row["limit_ns"] != self._limit_ns(tx, identity):
            raise StorageError("ACTIVE_TIME_LIMIT_MISMATCH")
        account = tx.execute("SELECT active_seconds FROM budget_accounts WHERE run_id=?", (identity.run_id,)).fetchone()
        if account is None or account[0] != float(row["total_ns"]) / _NS:
            raise AdmissionDenied("ACTIVE_TIME_PROJECTION_MISMATCH")
        return cast(sqlite3.Row, row)

    @staticmethod
    def _limit_ns(tx: SqliteUnitOfWork, identity: GraphIdentity) -> int | None:
        budget = read_run_limits(tx, identity.run_id).budget
        if budget is None:
            return None
        if budget.max_active_seconds > _MAX // _NS:
            raise AdmissionDenied("ACTIVE_TIME_LIMIT_UNREPRESENTABLE")
        return budget.max_active_seconds * _NS

    def _latest(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> sqlite3.Row | None:
        row = tx.execute("SELECT * FROM active_time_intervals WHERE run_id=? "
            "ORDER BY ordinal DESC LIMIT 1", (identity.run_id,)).fetchone()
        if row is not None and (row["graph_thread_id"], row["execution_epoch"], row["worker_id"], row["graph_version"],
                row["state_schema_version"]) != (identity.graph_thread_id, identity.execution_epoch,
                self.scheduler.worker_id, identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("ACTIVE_TIME_IDENTITY_CONFLICT")
        return cast(sqlite3.Row | None, row)

    def _read_clock(self, identity: GraphIdentity) -> int:
        value = self._clock()
        if type(value) is not int or not 0 <= value <= _MAX:
            raise AdmissionDenied("ACTIVE_TIME_CLOCK_INVALID")
        with self._lock:
            if value < self._last_read.get(identity, 0):
                raise AdmissionDenied("ACTIVE_TIME_CLOCK_BACKWARD")
            self._last_read[identity] = value
        return value

    def _transaction_anchors(self, tx: SqliteUnitOfWork, identity: GraphIdentity,
                             interval: sqlite3.Row | None) -> _RunAnchors:
        with self._lock:
            anchors = self._anchors.get(identity.run_id)
            if anchors is None or anchors.transaction_id != tx.transaction_id:
                persisted = None if interval is None or interval["status"] != "open" else (
                    interval["id"], interval["origin_ns"])
                known = persisted if anchors is not None and persisted in (anchors.original, anchors.current) else None
                anchors = _RunAnchors(tx.transaction_id, known, known)
                self._anchors[identity.run_id] = anchors
            return anchors

    def _elapsed(self, tx: SqliteUnitOfWork, identity: GraphIdentity, interval: sqlite3.Row) -> int:
        with self._lock:
            anchors = self._transaction_anchors(tx, identity, interval)
            if (interval["owner_token"] != self._owner_token
                    or (interval["id"], interval["origin_ns"]) != anchors.current):
                raise AdmissionDenied("ACTIVE_TIME_OWNER_LOST")
        current = self._read_clock(identity)
        if current < interval["high_water_ns"]:
            raise AdmissionDenied("ACTIVE_TIME_CLOCK_BACKWARD")
        return current

    def configure(self, identity: GraphIdentity) -> None:
        with self.database.transaction() as tx:
            run = self._run(tx, identity, claim=True)
            if run["status"] != "running":
                raise AdmissionDenied("ACTIVE_TIME_ENROLLMENT_REFUSED")
            limit_ns = self._limit_ns(tx, identity)
            for table in _HISTORY:
                if tx.execute(f"SELECT 1 FROM {table} WHERE run_id=? LIMIT 1", (identity.run_id,)).fetchone():
                    raise AdmissionDenied("ACTIVE_TIME_EXECUTION_HISTORY_PRESENT")
            if (run["applied_input_seq"] != 0 or run["result_message_id"] is not None
                    or tx.execute("SELECT 1 FROM run_input_entries WHERE run_id=? AND status<>'received' LIMIT 1",
                        (identity.run_id,)).fetchone()
                    or tx.execute("SELECT 1 FROM agent_plan_heads WHERE run_id=? AND plan_id IS NOT NULL", (identity.run_id,)).fetchone()
                    or tx.execute("SELECT 1 FROM agent_loop_states WHERE run_id=? AND version<>0", (identity.run_id,)).fetchone()):
                raise AdmissionDenied("ACTIVE_TIME_EXECUTION_HISTORY_PRESENT")
            account = tx.execute("SELECT * FROM budget_accounts WHERE run_id=?", (identity.run_id,)).fetchone()
            if account is not None and any(account[key] != 0 for key in (
                    "model_attempts", "consumed_tokens", "reserved_tokens", "active_seconds", "reserved_seconds")):
                raise AdmissionDenied("ACTIVE_TIME_LEGACY_CONSUMPTION")
            state = self._state(tx, identity, required=False)
            if state is not None:
                if state["limit_ns"] != limit_ns or self._latest(tx, identity) is not None:
                    raise AdmissionDenied("ACTIVE_TIME_ALREADY_STARTED")
                return
            if account is None:
                tx.execute("INSERT INTO budget_accounts(run_id) VALUES (?)", (identity.run_id,))
            tx.execute("INSERT INTO active_time_runs(run_id,mode,limit_ns) VALUES(?,?,?)", (identity.run_id, _MODE, limit_ns))
            tx.commit()

    def managed(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> bool:
        self._run(tx, identity, claim=False)
        return self._state(tx, identity, required=False) is not None

    def begin(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> None:
        self._run(tx, identity, claim=True)
        state = self._state(tx, identity)
        assert state is not None
        self.require_available(tx, identity)
        interval = self._latest(tx, identity)
        if interval is not None and interval["status"] == "open":
            return
        if state["version"] >= _VERSION_MAX or (interval is not None and interval["ordinal"] >= _VERSION_MAX):
            raise AdmissionDenied("ACTIVE_TIME_OVERFLOW")
        origin, identifier = self._read_clock(identity), "active_" + uuid4().hex
        anchors = self._transaction_anchors(tx, identity, interval)
        tx.execute("INSERT INTO active_time_intervals(id,run_id,ordinal,graph_thread_id,execution_epoch,worker_id,"
            "graph_version,state_schema_version,owner_token,origin_ns,high_water_ns,status) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,'open')", (identifier, identity.run_id,
            1 if interval is None else interval["ordinal"] + 1, identity.graph_thread_id, identity.execution_epoch,
            self.scheduler.worker_id, identity.graph_version, identity.state_schema_version, self._owner_token, origin, origin))
        with self._lock:
            # Retain the transaction's original anchor until its commit/rollback is observed.
            anchors.current = (identifier, origin)

    def _checkpoint(self, tx: SqliteUnitOfWork, identity: GraphIdentity, *,
                    closure: tuple[str, str] | None = None) -> tuple[int, dict[str, Any]]:
        self._run(tx, identity, claim=True)
        state = self._state(tx, identity)
        assert state is not None
        interval = self._latest(tx, identity)
        if interval is None or interval["status"] == "closed":
            if closure is not None and interval is not None and closure != (interval["close_reason"], interval["close_evidence"]):
                raise AdmissionDenied("ACTIVE_TIME_CLOSE_CONFLICT")
            return state["version"], self.snapshot(tx, identity)
        current = self._elapsed(tx, identity, interval)
        delta = current - interval["high_water_ns"]
        if state["total_ns"] + delta > _MAX or (state["version"] >= _VERSION_MAX and (delta or closure)):
            raise AdmissionDenied("ACTIVE_TIME_OVERFLOW")
        if closure is not None:
            tx.execute("UPDATE active_time_intervals SET high_water_ns=?,status='closed',close_reason=?,close_evidence=? WHERE id=?",
                (current, *closure, interval["id"]))
        elif delta:
            tx.execute("UPDATE active_time_intervals SET high_water_ns=? WHERE id=?", (current, interval["id"]))
        return state["version"], self.snapshot(tx, identity)

    def checkpoint(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        return self._checkpoint(tx, identity)[1]

    def checkpoint_with_change(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> tuple[dict[str, Any], bool]:
        """Return verified facts and whether this transaction advanced their version."""
        version, result = self._checkpoint(tx, identity)
        return result, result["version"] != version

    def close(self, tx: SqliteUnitOfWork, identity: GraphIdentity, *, reason: str, evidence: dict[str, Any]) -> dict[str, Any]:
        if reason not in {"pause", "human", "terminal"} or type(evidence) is not dict or not evidence:
            raise AdmissionDenied("ACTIVE_TIME_CLOSE_EVIDENCE_INVALID")
        encoded = json.dumps(evidence, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 65536:
            raise AdmissionDenied("ACTIVE_TIME_CLOSE_EVIDENCE_INVALID")
        loads(encoded)
        return self._checkpoint(tx, identity, closure=(reason, encoded))[1]

    def snapshot(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        self._run(tx, identity, claim=False)
        state = self._state(tx, identity)
        assert state is not None
        interval = self._latest(tx, identity)
        facts = None if interval is None else dict(interval)
        if facts is not None and facts["close_evidence"] is not None:
            facts["close_evidence"] = loads(facts["close_evidence"])
        return {"kind": "run-active-time.v1", "identity": asdict(identity), "worker_id": self.scheduler.worker_id,
            "mode": state["mode"], "version": state["version"], "total_ns": state["total_ns"], "limit_ns": state["limit_ns"],
            "active_seconds": float(state["total_ns"]) / _NS, "interval": facts}

    def require_available(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> None:
        self._run(tx, identity, claim=True)
        state = self._state(tx, identity)
        assert state is not None
        total = state["total_ns"]
        interval = self._latest(tx, identity)
        if interval is not None and interval["status"] == "open":
            total += self._elapsed(tx, identity, interval) - interval["high_water_ns"]
        if total > _MAX:
            raise AdmissionDenied("ACTIVE_TIME_OVERFLOW")
        if state["limit_ns"] is not None and total >= state["limit_ns"]:
            raise AdmissionDenied("RUN_ACTIVE_TIME_EXCEEDED")
