"""Cross-process takeover restricted to claimed Runs with no execution history."""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime, timedelta
import sqlite3
from typing import Any, cast

from contracts.validation import loads, validate
from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.runtime.owners import BackendOwner, _json
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler


_HISTORY = (
    "graph_segments", "model_steps", "model_attempts", "tool_calls", "human_proposals",
    "approvals", "question_proposals", "questions", "input_applications", "context_assemblies",
    "generic_context_assemblies", "agent_context_snapshots", "agent_context_bindings",
    "agent_role_requests", "agent_decisions", "agent_plans", "agent_replans",
    "agent_completion_candidates", "agent_loop_events", "change_sets", "pause_confirmations",
    "active_time_intervals",
)


class UnstartedRunRecovery:
    def __init__(self, scheduler: RunScheduler) -> None:
        if scheduler.owner is None:
            raise ValueError("Recovery requires the current registered backend owner")
        self.scheduler, self.database, self.owner = scheduler, scheduler.database, scheduler.owner

    @staticmethod
    def _receipt(tx: SqliteUnitOfWork, recovery_id: str, digest: str) -> GraphIdentity | None:
        row = tx.execute("SELECT request_hash,identity FROM unstarted_recoveries WHERE recovery_id=?", (recovery_id,)).fetchone()
        if row is None:
            return None
        if row["request_hash"] != digest:
            raise IdempotencyConflict("Recovery identity is bound to another request")
        identity = GraphIdentity(**loads(row["identity"]))
        encode_graph_document(identity)
        return identity

    def _basis(self, tx: SqliteUnitOfWork, identity: GraphIdentity, version: int, *,
               cancelling: bool = False) -> tuple[sqlite3.Row, sqlite3.Row]:
        self.scheduler.require_ready()
        self.owner.require_current(tx)
        row = tx.execute("SELECT r.*,c.graph_version,c.state_schema_version,c.deadline_at FROM runs r "
                         "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)).fetchone()
        if row is None or (row["graph_thread_id"], row["execution_epoch"], row["graph_version"], row["state_schema_version"]) != (
                identity.graph_thread_id, identity.execution_epoch, identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("RECOVERY_IDENTITY_CONFLICT")
        if row["version"] != version:
            raise AdmissionDenied("RUN_VERSION_CONFLICT")
        statuses = {"running", "recovering", "recovery_required"}
        if cancelling:
            statuses.add("cancelling")
        if row["status"] not in statuses or row["worker_id"] == self.owner.worker_id:
            raise AdmissionDenied("RECOVERY_OWNER_CONFLICT")
        if cancelling and row["cancel_requested_at"] is None:
            raise AdmissionDenied("CANCELLATION_INTENT_REQUIRED")
        if ((not cancelling and (row["pause_status"] != "active" or row["cancel_requested_at"] is not None
                                or row["stop_reason"] is not None))
                or row["blocking_approval_id"] is not None or row["blocking_question_id"] is not None):
            raise AdmissionDenied("RECOVERY_CONTROL_BLOCKED")
        if not cancelling and self.scheduler.clock() >= datetime.fromisoformat(row["deadline_at"].replace("Z", "+00:00")):
            raise AdmissionDenied("RUN_DEADLINE_EXCEEDED")
        if not tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                          (identity.run_id, row["workspace_id"])).fetchone():
            raise AdmissionDenied("WORKSPACE_CLAIM_CONFLICT")
        original = tx.execute("SELECT b.* FROM run_backend_owners o JOIN backend_owners b USING(worker_id) "
                              "WHERE o.run_id=? AND o.execution_epoch=? AND o.worker_id=?",
                              (identity.run_id, identity.execution_epoch, row["worker_id"])).fetchone()
        if original is None or loads(original["storage_binding"]) != self.owner.storage_binding:
            raise AdmissionDenied("RECOVERY_ORIGINAL_OWNER_UNVERIFIED")
        for table in _HISTORY:
            if tx.execute(f"SELECT 1 FROM {table} WHERE run_id=? LIMIT 1", (identity.run_id,)).fetchone():
                raise AdmissionDenied("RECOVERY_EXECUTION_HISTORY_PRESENT")
        if (row["applied_input_seq"] != 0 or row["result_message_id"] is not None
                or tx.execute("SELECT 1 FROM run_input_entries WHERE run_id=? AND status<>'received' LIMIT 1",
                              (identity.run_id,)).fetchone()
                or tx.execute("SELECT 1 FROM agent_plan_heads WHERE run_id=? AND plan_id IS NOT NULL", (identity.run_id,)).fetchone()
                or tx.execute("SELECT 1 FROM agent_loop_states WHERE run_id=? AND version<>0", (identity.run_id,)).fetchone()):
            raise AdmissionDenied("RECOVERY_EXECUTION_HISTORY_PRESENT")
        budget = tx.execute("SELECT * FROM budget_accounts WHERE run_id=?", (identity.run_id,)).fetchone()
        if budget is not None and any(budget[key] != 0 for key in (
                "model_attempts", "consumed_tokens", "reserved_tokens", "active_seconds", "reserved_seconds")):
            raise AdmissionDenied("RECOVERY_EXECUTION_HISTORY_PRESENT")
        return cast(sqlite3.Row, row), cast(sqlite3.Row, original)

    async def recover(self, identity: GraphIdentity, *, expected_run_version: int,
                      recovery_id: str) -> GraphIdentity:
        with self.scheduler.health.lifecycle.operation():
            return await self._recover_scoped(identity, expected_run_version=expected_run_version, recovery_id=recovery_id)

    async def _recover_scoped(self, identity: GraphIdentity, *, expected_run_version: int,
                              recovery_id: str) -> GraphIdentity:
        try:
            return await self._recover(identity, expected_run_version=expected_run_version, recovery_id=recovery_id)
        except IdempotencyConflict:
            raise
        except (sqlite3.Error, OSError, StorageError):
            self.scheduler.health.storage_fault("RECOVERY_STORAGE_FAULT")
            raise

    async def _recover(self, identity: GraphIdentity, *, expected_run_version: int,
                       recovery_id: str) -> GraphIdentity:
        encode_graph_document(identity)
        validate("common.schema.json", recovery_id, "Id", version=2)
        if type(expected_run_version) is not int or not 1 <= expected_run_version <= 9007199254740991:
            raise ValueError("A precise Run version is required")
        digest = request_digest({"identity": asdict(identity), "expected_run_version": expected_run_version,
                                 "worker_id": self.owner.worker_id, "instance_id": self.owner.instance_id})
        with self.database.transaction() as tx:
            receipt = self._receipt(tx, recovery_id, digest)
            if receipt is not None:
                return receipt
            _, original = self._basis(tx, identity, expected_run_version)
            original_facts = dict(original)
        process = BackendOwner.registered_identity(original_facts["process_identity"])
        observation = self.owner.probe.inspect(process)
        if observation.identity != process or observation.state != "exited":
            raise AdmissionDenied("RECOVERY_ORIGINAL_OWNER_NOT_EXITED")
        observed_at = utc_timestamp(self.scheduler.clock())
        checkpoints = self.owner.checkpoints
        async with checkpoints.hold_absent_thread(identity.graph_thread_id) as absence:
            if (absence.store_instance_id != checkpoints.store_instance_id
                    or absence.graph_thread_id != identity.graph_thread_id
                    or type(absence.checkpoint_rows) is not int or absence.checkpoint_rows != 0
                    or type(absence.write_rows) is not int or absence.write_rows != 0):
                raise AdmissionDenied("RECOVERY_CHECKPOINT_ABSENCE_UNVERIFIED")
            # No await separates the held checkpoint fence from the business CAS.
            with self.database.transaction() as tx:
                receipt = self._receipt(tx, recovery_id, digest)
                if receipt is not None:
                    return receipt
                row, original = self._basis(tx, identity, expected_run_version)
                if dict(original) != original_facts:
                    raise AdmissionDenied("RECOVERY_ORIGINAL_OWNER_UNVERIFIED")
                target = replace(identity, execution_epoch=identity.execution_epoch + 1)
                encode_graph_document(target)
                now = self.scheduler.clock()
                version = expected_run_version
                if row["status"] != "recovering":
                    tx.execute("UPDATE runs SET status='recovering',version=version+1 WHERE id=?", (identity.run_id,))
                    version += 1
                    append_run_event(tx, identity.run_id, "run.status_changed", {"from": row["status"], "to": "recovering"}, utc_timestamp(now))
                changed = tx.execute("UPDATE runs SET status='running',worker_id=?,execution_epoch=?,"
                                     "version=version+1,lease_expires_at=?,recovery_reason=NULL WHERE id=? AND version=? "
                                     "AND execution_epoch=? AND worker_id=?", (
                                         self.owner.worker_id, target.execution_epoch, utc_timestamp(now + timedelta(seconds=30)),
                                         identity.run_id, version, identity.execution_epoch, original["worker_id"]))
                if changed.rowcount != 1:
                    raise AdmissionDenied("RECOVERY_IDENTITY_CONFLICT")
                self.owner.bind_run(tx, target, now=utc_timestamp(now))
                evidence: dict[str, Any] = {
                    "kind": "unstarted-owner-takeover.v1", "original": original_facts,
                    "observation": asdict(observation), "observed_at": observed_at,
                    "absence": asdict(absence), "run_before": dict(row),
                }
                tx.execute("INSERT INTO unstarted_recoveries VALUES(?,?,?,?,?,?,?,?,?,?,?)", (
                    recovery_id, digest, identity.run_id, identity.execution_epoch, original["worker_id"],
                    target.execution_epoch, self.owner.worker_id, version + 1,
                    _json(evidence), _json(asdict(target)), utc_timestamp(now)))
                append_run_event(tx, identity.run_id, "run.status_changed", {"from": "recovering", "to": "running"}, utc_timestamp(now))
                self.scheduler.require_ready()
                self.owner.require_current(tx)
                tx.commit()
                return target
