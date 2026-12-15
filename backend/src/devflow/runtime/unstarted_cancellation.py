"""Cancel a deceased backend's claimed Run only when both stores prove no work."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
from dataclasses import asdict
import sqlite3
from typing import Any, cast

from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.sqlite.repositories.messages import MessageRepository
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation_dispositions import snapshot_dispositions
from devflow.runtime.owners import BackendOwner
from devflow.application.common.errors import AdmissionDenied
from devflow.application.workspace_protection.checkpoint import CheckpointAbsence
from devflow.agent.state.ports import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.termination import commit_terminal
from devflow.runtime.unstarted_recovery import UnstartedRunRecovery


class UnstartedRunCancellation:
    """Consumes an existing cancellation intent without authorizing continuation.

    No new execution epoch, driver or synthetic local-retirement fact is created.
    The current instance must independently hold the original stores and prove
    that the registered original backend root exited before trusting absence.
    """

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore, *,
                 projection_policy: ApprovalRedactionPolicy) -> None:
        if not isinstance(projection_policy, ApprovalRedactionPolicy):
            raise ValueError("A trusted projection policy is required")
        self.recovery = UnstartedRunRecovery(scheduler)
        self.scheduler, self.database, self.store = scheduler, scheduler.database, store
        self.owner, self.policy = self.recovery.owner, projection_policy
        self.messages = MessageRepository(self.database)

    def _prior(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any] | None:
        prior = tx.find_receipt("cancelled:" + identity.run_id, identity.run_id, {"identity": asdict(identity)})
        if prior is None:
            return None
        result = cast(dict[str, Any], prior.response_body)
        row = tx.execute("SELECT status,result_message_id,execution_epoch,graph_thread_id FROM runs WHERE id=?",
                         (identity.run_id,)).fetchone()
        if row is None or tuple(row) != ("cancelled", result["result_message_id"], identity.execution_epoch, identity.graph_thread_id):
            raise AdmissionDenied("CANCELLATION_RECEIPT_MISMATCH")
        return result

    def _barrier(self, tx: SqliteUnitOfWork, identity: GraphIdentity, version: int,
                 absence: CheckpointAbsence, original: dict[str, Any]) -> dict[str, Any]:
        checkpoints = self.owner.checkpoints
        if (absence.store_instance_id != checkpoints.store_instance_id
                or absence.graph_thread_id != identity.graph_thread_id
                or type(absence.checkpoint_rows) is not int or absence.checkpoint_rows != 0
                or type(absence.write_rows) is not int or absence.write_rows != 0):
            raise AdmissionDenied("RECOVERY_CHECKPOINT_ABSENCE_UNVERIFIED")
        row, owner = self.recovery._basis(tx, identity, version, cancelling=True)
        if dict(owner) != original:
            raise AdmissionDenied("RECOVERY_ORIGINAL_OWNER_UNVERIFIED")
        claim = tx.execute("SELECT * FROM workspace_claims WHERE run_id=?", (identity.run_id,)).fetchone()
        return {"identity": asdict(identity), "worker_id": row["worker_id"], "run": dict(row),
                "claim": dict(claim), "absence": asdict(absence), "original_owner": original,
                "dispositions": snapshot_dispositions(tx, identity, reason="RUN_CANCELLED")}

    async def settle_cancel(self, identity: GraphIdentity, *, expected_run_version: int) -> dict[str, Any]:
        with self.scheduler.health.lifecycle.operation():
            task = self.scheduler.health.lifecycle.spawn(
                lambda: self._settle_cancel(identity, expected_run_version=expected_run_version))
            return await asyncio.shield(task)

    async def _settle_cancel(self, identity: GraphIdentity, *, expected_run_version: int) -> dict[str, Any]:
        encode_graph_document(identity)
        if type(expected_run_version) is not int or not 1 <= expected_run_version <= 9007199254740991:
            raise ValueError("A precise Run version is required")
        try:
            return await self._settle(identity, expected_run_version)
        except IdempotencyConflict:
            raise
        except (sqlite3.Error, OSError, StorageError, ArtifactError):
            self.scheduler.health.storage_fault("UNSTARTED_CANCELLATION_STORAGE_FAULT")
            raise

    async def _settle(self, identity: GraphIdentity, version: int) -> dict[str, Any]:
        with self.database.transaction() as tx:
            self.scheduler.lease.require_held()
            prior = self._prior(tx, identity)
            if prior is not None:
                return prior
            _, original = self.recovery._basis(tx, identity, version, cancelling=True)
            original_facts = dict(original)
        process = BackendOwner.registered_identity(original_facts["process_identity"])
        observation = self.owner.probe.inspect(process)
        if observation.identity != process or observation.state != "exited":
            raise AdmissionDenied("RECOVERY_ORIGINAL_OWNER_NOT_EXITED")
        observed_at = utc_timestamp(self.scheduler.clock())
        async with self.owner.checkpoints.hold_absent_thread(identity.graph_thread_id) as absence:
            def barrier(tx: SqliteUnitOfWork) -> dict[str, Any]:
                return self._barrier(tx, identity, version, absence, original_facts)

            with self.database.transaction() as tx:
                prior = self._prior(tx, identity)
                if prior is not None:
                    return prior
                basis = barrier(tx)
            evidence = {"kind": "unstarted-cancellation.v1", "basis": basis,
                        "observation": asdict(observation), "observed_at": observed_at}
            summary = "Cancelled before execution. The original backend exited; no graph or operation was dispatched."
            return await commit_terminal(self.scheduler, self.store, coordinator=None, messages=self.messages,
                policy=self.policy, identity=identity, basis=basis, evidence_document=evidence,
                summary=summary, outcome="cancelled", barrier=barrier,
                prior=lambda tx: self._prior(tx, identity))
