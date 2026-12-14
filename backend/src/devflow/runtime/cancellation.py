"""Cancel a current owner only after its original execution has retired."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
from dataclasses import asdict
import math
import sqlite3
from typing import Any, cast

from contracts.validation import loads, validate
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.graph import GraphIdentity
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.scheduler import RunScheduler, _event, _stamp
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.runtime.termination import commit_terminal, execution_basis


_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


class RunCancellationService:
    """Internal capability, bound to the actual same-process execution owners.

    Unknown effects and ownership after restart require a separate recovery proof.
    Intent acceptance is never proof of stopped execution or released claims.
    """

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore, *,
                 coordinator: GraphCoordinator, models: ModelGateway, tools: ReadOnlyToolGateway,
                 projection_policy: ApprovalRedactionPolicy) -> None:
        if (coordinator._scheduler is not scheduler or models.scheduler is not scheduler
                or tools._scheduler is not scheduler or tools._store is not store
                or not isinstance(projection_policy, ApprovalRedactionPolicy)):
            raise ValueError("Cancellation requires the actual shared execution owners")
        self.scheduler, self.store = scheduler, store
        self.coordinator, self.models, self.tools = coordinator, models, tools
        self.database = scheduler.database
        self.messages, self.policy = MessageRepository(self.database), projection_policy
        self._settlements: dict[GraphIdentity, asyncio.Task[dict[str, Any]]] = {}

    def signal_stop(self, identity: GraphIdentity) -> None:
        self.coordinator.signal_stop(identity)
        self.models.signal_stop(identity)
        self.tools.signal_stop(identity)

    def _run(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> sqlite3.Row:
        self.scheduler.lease.require_held()
        row = tx.execute("SELECT r.*,c.graph_version,c.state_schema_version FROM runs r "
            "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (identity.run_id,)).fetchone()
        if row is None or (row["graph_thread_id"], row["execution_epoch"], row["worker_id"],
                            row["graph_version"], row["state_schema_version"]) != (
                identity.graph_thread_id, identity.execution_epoch, self.scheduler.worker_id,
                identity.graph_version, identity.state_schema_version):
            raise AdmissionDenied("EXECUTION_IDENTITY_CONFLICT")
        return cast(sqlite3.Row, row)

    def request_cancel(self, identity: GraphIdentity, *, expected_run_version: int,
                       idempotency_key: str) -> dict[str, Any]:
        """Persist the original command before signalling; a storage fault still stops."""
        with self.scheduler.health.lifecycle.operation():
            return self._request_cancel(identity, expected_run_version=expected_run_version, idempotency_key=idempotency_key)

    def _request_cancel(self, identity: GraphIdentity, *, expected_run_version: int,
                        idempotency_key: str) -> dict[str, Any]:
        try:
            with self.database.transaction() as tx:
                response = self._request_cancel_in(tx, identity, expected_run_version=expected_run_version,
                    idempotency_key=idempotency_key)
                tx.commit()
        except IdempotencyConflict:
            raise
        except (StorageError, sqlite3.DatabaseError):
            self.scheduler.health.storage_fault("CANCELLATION_STORAGE_UNAVAILABLE")
            self.signal_stop(identity)
            raise
        if response["status"] == "cancelling":
            self.signal_stop(identity)
        return response

    def _request_cancel_in(self, tx: SqliteUnitOfWork, identity: GraphIdentity, *,
                           expected_run_version: int, idempotency_key: str) -> dict[str, Any]:
        """Stage the original cancellation intent without committing or signalling."""
        validate("api.schema.json", {"expected_run_version": expected_run_version}, "VersionRequest", version=2)
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128:
            raise ValueError("A bounded idempotency key is required")
        request = {"identity": asdict(identity), "expected_run_version": expected_run_version}
        row = self._run(tx, identity)
        prior = tx.find_receipt("cancel:" + identity.run_id, idempotency_key, request)
        if prior is not None:
            return cast(dict[str, Any], prior.response_body)
        if row["version"] != expected_run_version:
            raise AdmissionDenied("RUN_VERSION_CONFLICT")
        now = _stamp(self.scheduler.clock())
        if row["status"] not in _TERMINAL:
            tx.execute("UPDATE runs SET status='cancelling',cancel_requested_at=coalesce(cancel_requested_at,?),"
                "version=version+1 WHERE id=?", (now, identity.run_id))
            if row["status"] != "cancelling":
                _event(tx, identity.run_id, "run.status_changed", {"from": row["status"], "to": "cancelling"}, now)
        response = {"identity": asdict(identity), "command_id": idempotency_key,
            "run_id": identity.run_id, "status": row["status"] if row["status"] in _TERMINAL else "cancelling",
            "run_version": row["version"] + int(row["status"] not in _TERMINAL)}
        tx.store_receipt("cancel:" + identity.run_id, idempotency_key, request,
            200 if row["status"] in _TERMINAL else 202, response, now)
        return response

    def _intent(self, tx: SqliteUnitOfWork, identity: GraphIdentity, command_id: str) -> None:
        receipt = tx.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                             ("cancel:" + identity.run_id, command_id)).fetchone()
        if receipt is None:
            raise AdmissionDenied("CANCELLATION_INTENT_REQUIRED")
        body = loads(receipt[0])
        if body.get("identity") != asdict(identity) or body.get("status") != "cancelling":
            raise AdmissionDenied("CANCELLATION_INTENT_REQUIRED")

    def _prior(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any] | None:
        prior = tx.find_receipt("cancelled:" + identity.run_id, identity.run_id, {"identity": asdict(identity)})
        if prior is None:
            return None
        result = cast(dict[str, Any], prior.response_body)
        row = self._run(tx, identity)
        if row["status"] != "cancelled" or row["result_message_id"] != result["result_message_id"]:
            raise AdmissionDenied("CANCELLATION_RECEIPT_MISMATCH")
        return result

    def _barrier(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        row = self._run(tx, identity)
        if row["status"] in _TERMINAL or row["cancel_requested_at"] is None:
            raise AdmissionDenied("CANCELLATION_INTENT_REQUIRED")
        return execution_basis(tx, identity, row, coordinator=self.coordinator,
            models=self.models, tools=self.tools, reason="RUN_CANCELLED", terminal_graph=True)

    def _uncertain(self, identity: GraphIdentity, code: str) -> None:
        with self.database.transaction() as tx:
            run = self._run(tx, identity)
            if run["status"] in _TERMINAL or run["cancel_requested_at"] is None:
                return
            if run["status"] != "recovery_required" or run["recovery_reason"] != code:
                tx.execute("UPDATE runs SET status='recovery_required',recovery_reason=?,version=version+1 WHERE id=?",
                           (code, identity.run_id))
                if run["status"] != "recovery_required":
                    _event(tx, identity.run_id, "run.status_changed",
                        {"from": run["status"], "to": "recovery_required"}, _stamp(self.scheduler.clock()))
                tx.commit()

    async def settle_cancel(self, identity: GraphIdentity, *, command_id: str, timeout: float = 5.0) -> dict[str, Any]:
        with self.scheduler.health.lifecycle.operation():
            return await self._begin_settlement(identity, command_id=command_id, timeout=timeout)

    async def _begin_settlement(self, identity: GraphIdentity, *, command_id: str, timeout: float) -> dict[str, Any]:
        if isinstance(timeout, bool) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Cancellation drain timeout must be in (0, 60]")
        with self.database.transaction() as tx:
            self._intent(tx, identity, command_id)
            prior = self._prior(tx, identity)
            if prior is not None:
                return prior
        task = self._settlements.get(identity)
        if task is None or task.done():
            task = self.scheduler.health.lifecycle.spawn(lambda: self._settle(identity, command_id, timeout))
            self._settlements[identity] = task

            def done(completed: asyncio.Task[dict[str, Any]]) -> None:
                if self._settlements.get(identity) is completed:
                    self._settlements.pop(identity, None)
                if not completed.cancelled():
                    completed.exception()

            task.add_done_callback(done)
        return await asyncio.shield(task)

    async def _settle(self, identity: GraphIdentity, command_id: str, timeout: float) -> dict[str, Any]:
        self.signal_stop(identity)
        deadline = asyncio.get_running_loop().time() + timeout
        def remaining() -> float:
            return max(0.0, deadline - asyncio.get_running_loop().time())
        try:
            # Start all passive drains before waiting so the original graph can finish.
            drains = await asyncio.gather(self.models.drain_run(identity, remaining()),
                self.tools.drain_run(identity, remaining()), self.coordinator.drain_for_termination(identity, remaining()),
                return_exceptions=True)
            for drained in drains:
                if isinstance(drained, BaseException):
                    raise drained
            if not drains[0] or not drains[2]:
                raise AdmissionDenied("CANCELLATION_DRAIN_UNVERIFIED")
            self.coordinator.confirm_for_termination(identity)
            with self.database.snapshot() as connection:
                planned = connection.execute("SELECT c.id FROM tool_calls c LEFT JOIN process_plans p ON p.call_id=c.id "
                    "WHERE c.run_id=? AND c.reservation_id IS NULL AND (c.status='planned' OR "
                    "(p.call_id IS NOT NULL AND c.status IN ('cancelled','denied'))) ORDER BY c.rowid",
                    (identity.run_id,)).fetchall()
            for call in planned:
                if remaining() <= 0:
                    raise AdmissionDenied("CANCELLATION_DRAIN_UNVERIFIED")
                async with asyncio.timeout(remaining()):
                    await self.tools.cancel_planned(identity, call["id"])
            if not await self.tools.drain_run(identity, remaining()):
                raise AdmissionDenied("CANCELLATION_DRAIN_UNVERIFIED")
            with self.database.transaction() as tx:
                self._intent(tx, identity, command_id)
                basis = self._barrier(tx, identity)
                activity = self.scheduler._activity_for(tx, identity)
                if activity is not None:
                    activity.close_terminal(tx, identity, basis)
                    basis = self._barrier(tx, identity)
                    tx.commit()
            def checked(tx: SqliteUnitOfWork) -> dict[str, Any]:
                self._intent(tx, identity, command_id)
                return self._barrier(tx, identity)
            return await commit_terminal(self.scheduler, self.store, coordinator=self.coordinator,
                messages=self.messages, policy=self.policy, identity=identity, basis=basis,
                evidence_document={"kind": "owned_cancellation.v1", "command_id": command_id,
                    "basis": basis, "projection_policy": self.policy.version},
                summary="Run cancelled. Execution has stopped; recorded work and usage are retained.",
                outcome="cancelled", barrier=checked, prior=lambda tx: self._prior(tx, identity), terminal_graph=True)
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self.scheduler.health.storage_fault("CANCELLATION_STORAGE_UNAVAILABLE")
            raise
        except (AdmissionDenied, TimeoutError) as error:
            code = error.code if isinstance(error, AdmissionDenied) else "CANCELLATION_DRAIN_UNVERIFIED"
            if code != "CANCELLATION_BASIS_CHANGED":
                try:
                    self._uncertain(identity, code)
                except (StorageError, sqlite3.DatabaseError):
                    self.scheduler.health.storage_fault("CANCELLATION_STORAGE_UNAVAILABLE")
                    raise
            raise AdmissionDenied(code) from error
