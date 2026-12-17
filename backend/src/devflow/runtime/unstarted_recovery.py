"""Cross-process takeover restricted to claimed Runs with no execution history."""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import timedelta
import sqlite3
from typing import Any

from contracts.validation import loads, validate
from devflow.application.recovery.unstarted import require_absence, require_version
from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.runtime.owners import BackendOwner, _json
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.infrastructure.sqlite.repositories.events import append_run_event
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.infrastructure.sqlite.repositories import recovery
from devflow.infrastructure.sqlite.repositories.runs import TerminalLedger
from devflow.application.recovery.unstarted import require_candidate, require_unused_budget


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

    def require_basis(self, tx: SqliteUnitOfWork, identity: GraphIdentity, version: int, *,
               cancelling: bool = False) -> tuple[sqlite3.Row, sqlite3.Row]:
        self.scheduler.require_ready()
        self.owner.require_current(tx)
        row = recovery.candidate(tx, identity)
        require_candidate(row, identity, version, self.owner.worker_id, self.scheduler.clock, cancelling)
        assert row is not None
        ledger = TerminalLedger(tx, identity.run_id)
        if ledger.claim(row["workspace_id"]) is None:
            raise AdmissionDenied("WORKSPACE_CLAIM_CONFLICT")
        original = recovery.previous_owner(tx, identity, row["worker_id"])
        if original is None or loads(original["storage_binding"]) != self.owner.storage_binding:
            raise AdmissionDenied("RECOVERY_ORIGINAL_OWNER_UNVERIFIED")
        if recovery.has_history(tx, identity) or row["applied_input_seq"] != 0 or row["result_message_id"] is not None:
            raise AdmissionDenied("RECOVERY_EXECUTION_HISTORY_PRESENT")
        require_unused_budget(ledger.account())
        return row, original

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
        require_version(expected_run_version)
        digest = request_digest({"identity": asdict(identity), "expected_run_version": expected_run_version,
                                 "worker_id": self.owner.worker_id, "instance_id": self.owner.instance_id})
        with self.database.transaction() as tx:
            receipt = self._receipt(tx, recovery_id, digest)
            if receipt is not None:
                return receipt
            _, original = self.require_basis(tx, identity, expected_run_version)
            original_facts = dict(original)
        process = BackendOwner.registered_identity(original_facts["process_identity"])
        observation = self.owner.probe.inspect(process)
        if observation.identity != process or observation.state != "exited":
            raise AdmissionDenied("RECOVERY_ORIGINAL_OWNER_NOT_EXITED")
        observed_at = utc_timestamp(self.scheduler.clock())
        checkpoints = self.owner.checkpoints
        async with checkpoints.hold_absent_thread(identity.graph_thread_id) as absence:
            require_absence(absence, checkpoints.store_instance_id, identity)
            # No await separates the held checkpoint fence from the business CAS.
            with self.database.transaction() as tx:
                receipt = self._receipt(tx, recovery_id, digest)
                if receipt is not None:
                    return receipt
                row, original = self.require_basis(tx, identity, expected_run_version)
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
