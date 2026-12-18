"""Recover an unstarted Run under the original checkpoint absence hold."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from typing import Any, Protocol

from contracts.validation import loads, validate
from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict
from devflow.application.common.ports import BusinessUnitOfWork
from devflow.application.common.serialization import request_digest
from devflow.application.common.time import utc_timestamp
from devflow.application.recovery.unstarted import (
    require_absence,
    require_candidate,
    require_original_exit,
    require_unused_budget,
    require_version,
)
from devflow.application.runs.ports import GraphIdentity, RunRow
from devflow.application.tool_execution.backend_process import BackendProcessIdentity, BackendProcessProbe
from devflow.application.workspace_protection.checkpoint import CheckpointAbsencePort


class RecoveryStore[Tx](Protocol):
    def candidate(self, tx: Tx, identity: GraphIdentity) -> RunRow | None: ...
    def previous_owner(self, tx: Tx, identity: GraphIdentity, worker_id: str) -> RunRow | None: ...
    def claimed(self, tx: Tx, run_id: str, workspace_id: str) -> bool: ...
    def account(self, tx: Tx, run_id: str) -> RunRow | None: ...
    def has_history(self, tx: Tx, identity: GraphIdentity) -> bool: ...
    def read_receipt(self, tx: Tx, recovery_id: str) -> RunRow | None: ...
    def mark_recovering(self, tx: Tx, run_id: str) -> None: ...
    def transfer(
        self,
        tx: Tx,
        identity: GraphIdentity,
        target: GraphIdentity,
        *,
        previous_worker: str,
        worker_id: str,
        version: int,
        lease_expires: str,
    ) -> bool: ...
    def store_receipt(
        self,
        tx: Tx,
        identity: GraphIdentity,
        target: GraphIdentity,
        *,
        recovery_id: str,
        digest: str,
        previous_worker: str,
        worker_id: str,
        version: int,
        evidence: dict[str, Any],
        now: str,
    ) -> None: ...
    def status_changed(self, tx: Tx, run_id: str, previous: str, current: str, now: str) -> None: ...


class RecoveryOwner[Tx](Protocol):
    worker_id: str
    instance_id: str
    storage_binding: dict[str, Any]
    checkpoints: CheckpointAbsencePort
    probe: BackendProcessProbe

    def registered_identity(self, value: str) -> BackendProcessIdentity: ...
    def require_current(self, tx: Tx) -> None: ...
    def bind_run(self, tx: Tx, identity: GraphIdentity, *, now: str) -> None: ...


class UnstartedTakeover[Tx: BusinessUnitOfWork]:
    def __init__(
        self,
        *,
        transaction: Callable[[], AbstractContextManager[Tx]],
        store: RecoveryStore[Tx],
        owner: RecoveryOwner[Tx],
        clock: Callable[[], datetime],
        require_ready: Callable[[], None],
        validate_identity: Callable[[GraphIdentity], object],
    ) -> None:
        self.transaction, self.store, self.owner = transaction, store, owner
        self.clock, self.require_ready, self.validate_identity = clock, require_ready, validate_identity

    def _receipt(self, tx: Tx, recovery_id: str, digest: str) -> GraphIdentity | None:
        row = self.store.read_receipt(tx, recovery_id)
        if row is None:
            return None
        if row["request_hash"] != digest:
            raise IdempotencyConflict("Recovery identity is bound to another request")
        identity = GraphIdentity(**loads(row["identity"]))
        self.validate_identity(identity)
        return identity

    def require_basis(
        self, tx: Tx, identity: GraphIdentity, version: int, *, cancelling: bool = False
    ) -> tuple[RunRow, RunRow]:
        self.require_ready()
        self.owner.require_current(tx)
        row = self.store.candidate(tx, identity)
        require_candidate(row, identity, version, self.owner.worker_id, self.clock, cancelling)
        assert row is not None
        if not self.store.claimed(tx, identity.run_id, row["workspace_id"]):
            raise AdmissionDenied("WORKSPACE_CLAIM_CONFLICT")
        original = self.store.previous_owner(tx, identity, row["worker_id"])
        if original is None or loads(original["storage_binding"]) != self.owner.storage_binding:
            raise AdmissionDenied("RECOVERY_ORIGINAL_OWNER_UNVERIFIED")
        if (
            self.store.has_history(tx, identity)
            or row["applied_input_seq"] != 0
            or row["result_message_id"] is not None
        ):
            raise AdmissionDenied("RECOVERY_EXECUTION_HISTORY_PRESENT")
        require_unused_budget(self.store.account(tx, identity.run_id))
        return row, original

    async def recover(self, identity: GraphIdentity, *, expected_run_version: int, recovery_id: str) -> GraphIdentity:
        self.validate_identity(identity)
        validate("common.schema.json", recovery_id, "Id", version=2)
        require_version(expected_run_version)
        digest = request_digest(
            {
                "identity": asdict(identity),
                "expected_run_version": expected_run_version,
                "worker_id": self.owner.worker_id,
                "instance_id": self.owner.instance_id,
            }
        )
        with self.transaction() as tx:
            receipt = self._receipt(tx, recovery_id, digest)
            if receipt is not None:
                return receipt
            _, original = self.require_basis(tx, identity, expected_run_version)
            original_facts = dict(original)
        process = self.owner.registered_identity(original_facts["process_identity"])
        observation = require_original_exit(self.owner.probe, process)
        observed_at = utc_timestamp(self.clock())
        checkpoints = self.owner.checkpoints
        async with checkpoints.hold_absent_thread(identity.graph_thread_id) as absence:
            require_absence(absence, checkpoints.store_instance_id, identity)
            # No await separates the held checkpoint fence from the business CAS.
            with self.transaction() as tx:
                receipt = self._receipt(tx, recovery_id, digest)
                if receipt is not None:
                    return receipt
                row, original = self.require_basis(tx, identity, expected_run_version)
                if dict(original) != original_facts:
                    raise AdmissionDenied("RECOVERY_ORIGINAL_OWNER_UNVERIFIED")
                target = replace(identity, execution_epoch=identity.execution_epoch + 1)
                self.validate_identity(target)
                now = self.clock()
                version = expected_run_version
                if row["status"] != "recovering":
                    self.store.mark_recovering(tx, identity.run_id)
                    version += 1
                    self.store.status_changed(tx, identity.run_id, row["status"], "recovering", utc_timestamp(now))
                if not self.store.transfer(
                    tx,
                    identity,
                    target,
                    previous_worker=original["worker_id"],
                    worker_id=self.owner.worker_id,
                    version=version,
                    lease_expires=utc_timestamp(now + timedelta(seconds=30)),
                ):
                    raise AdmissionDenied("RECOVERY_IDENTITY_CONFLICT")
                self.owner.bind_run(tx, target, now=utc_timestamp(now))
                evidence: dict[str, Any] = {
                    "kind": "unstarted-owner-takeover.v1",
                    "original": original_facts,
                    "observation": asdict(observation),
                    "observed_at": observed_at,
                    "absence": asdict(absence),
                    "run_before": dict(row),
                }
                self.store.store_receipt(
                    tx,
                    identity,
                    target,
                    recovery_id=recovery_id,
                    digest=digest,
                    previous_worker=original["worker_id"],
                    worker_id=self.owner.worker_id,
                    version=version + 1,
                    evidence=evidence,
                    now=utc_timestamp(now),
                )
                self.store.status_changed(tx, identity.run_id, "recovering", "running", utc_timestamp(now))
                self.require_ready()
                self.owner.require_current(tx)
                tx.commit()
                return target
