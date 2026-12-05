"""Determinate capacity failure, authorized by the original graph operation."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import math
import sqlite3
from typing import Any, cast

from contracts.validation import loads
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.artifacts import ArtifactError
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.storage import StorageError
from devflow.runtime.scheduler import RunScheduler, _event, _stamp
from devflow.runtime.termination import commit_terminal, execution_basis
from devflow.runtime.tools import ReadOnlyToolGateway


class RunFailureService:
    """Internal same-owner capability; arbitrary error codes are not accepted."""

    def __init__(self, scheduler: RunScheduler, store: LocalArtifactStore, *,
                 coordinator: GraphCoordinator, models: ModelGateway, tools: ReadOnlyToolGateway,
                 projection_policy: ApprovalRedactionPolicy) -> None:
        if (coordinator._scheduler is not scheduler or models.scheduler is not scheduler
                or tools._scheduler is not scheduler or tools._store is not store
                or not isinstance(projection_policy, ApprovalRedactionPolicy)):
            raise ValueError("Failure settlement requires the actual shared execution owners")
        self.scheduler, self.store, self.database = scheduler, store, scheduler.database
        self.coordinator, self.models, self.tools = coordinator, models, tools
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

    def request_failure(self, identity: GraphIdentity) -> dict[str, Any]:
        try:
            with self.database.transaction() as tx:
                run = self._run(tx, identity)
                origin = self.coordinator.failure_origin(tx, identity)
                request = {"identity": asdict(identity), "origin": origin}
                prior = tx.find_receipt("failure:" + identity.run_id, identity.run_id, request)
                if prior is not None:
                    response = cast(dict[str, Any], prior.response_body)
                else:
                    if (run["status"] in {"succeeded", "failed", "cancelled", "cancelling"}
                            or run["cancel_requested_at"] is not None or run["stop_reason"] not in {None, origin["error_code"]}):
                        raise AdmissionDenied("FAILURE_INTENT_CONFLICT")
                    now = _stamp(self.scheduler.clock())
                    tx.execute("UPDATE runs SET stop_reason=?,version=version+1 WHERE id=?", (origin["error_code"], identity.run_id))
                    response = {"identity": asdict(identity), "origin": origin, "run_version": run["version"] + 1}
                    tx.store_receipt("failure:" + identity.run_id, identity.run_id, request, 202, response, now)
                    tx.commit()
        except (StorageError, sqlite3.DatabaseError):
            self.scheduler.health.storage_fault("FAILURE_STORAGE_UNAVAILABLE")
            self.signal_stop(identity)
            raise
        self.signal_stop(identity)
        return response

    def _intent(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        run = self._run(tx, identity)
        row = tx.execute("SELECT response_body FROM command_receipts WHERE scope=? AND idempotency_key=?",
                         ("failure:" + identity.run_id, identity.run_id)).fetchone()
        if row is None or run["stop_reason"] != "CONTEXT_LIMIT_EXCEEDED" or run["cancel_requested_at"] is not None:
            raise AdmissionDenied("FAILURE_INTENT_REQUIRED")
        document = cast(dict[str, Any], loads(row[0]))
        if document.get("identity") != asdict(identity) or document.get("origin") != self.coordinator.failure_origin(tx, identity):
            raise AdmissionDenied("FAILURE_CAUSE_UNVERIFIED")
        return document

    def _prior(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any] | None:
        receipt = tx.find_receipt("failed:" + identity.run_id, identity.run_id, {"identity": asdict(identity)})
        if receipt is None:
            return None
        response = cast(dict[str, Any], receipt.response_body)
        run = self._run(tx, identity)
        if run["status"] != "failed" or run["result_message_id"] != response["result_message_id"]:
            raise AdmissionDenied("FAILURE_RECEIPT_MISMATCH")
        return response

    def _barrier(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        self._intent(tx, identity)
        run = self._run(tx, identity)
        if run["status"] not in {"recovering", "recovery_required"}:
            raise AdmissionDenied("FAILURE_INTENT_REQUIRED")
        return execution_basis(tx, identity, run, coordinator=self.coordinator,
            models=self.models, tools=self.tools, reason="RUN_FAILED", terminal_graph=True)

    async def settle_failure(self, identity: GraphIdentity, *, timeout: float = 5.0) -> dict[str, Any]:
        if isinstance(timeout, bool) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Failure drain timeout must be in (0, 60]")
        with self.database.transaction() as tx:
            prior = self._prior(tx, identity)
            if prior is not None:
                return prior
            self._intent(tx, identity)
        task = self._settlements.get(identity)
        if task is None or task.done():
            task = asyncio.create_task(self._settle(identity, timeout))
            self._settlements[identity] = task

            def done(completed: asyncio.Task[dict[str, Any]]) -> None:
                if self._settlements.get(identity) is completed:
                    self._settlements.pop(identity, None)
                if not completed.cancelled():
                    completed.exception()
            task.add_done_callback(done)
        return await asyncio.shield(task)

    async def _settle(self, identity: GraphIdentity, timeout: float) -> dict[str, Any]:
        self.signal_stop(identity)
        deadline = asyncio.get_running_loop().time() + timeout
        def remaining() -> float:
            return max(0.0, deadline - asyncio.get_running_loop().time())
        try:
            drained = await asyncio.gather(self.models.drain_run(identity, remaining()),
                self.tools.drain_run(identity, remaining()), self.coordinator.drain_for_termination(identity, remaining()),
                return_exceptions=True)
            for result in drained:
                if isinstance(result, BaseException):
                    raise result
            if not drained[0] or not drained[2]:
                raise AdmissionDenied("FAILURE_DRAIN_UNVERIFIED")
            self.coordinator.confirm_for_termination(identity)
            with self.database.snapshot() as connection:
                planned = connection.execute("SELECT c.id FROM tool_calls c LEFT JOIN process_plans p ON p.call_id=c.id "
                    "WHERE c.run_id=? AND c.reservation_id IS NULL AND (c.status='planned' OR "
                    "(p.call_id IS NOT NULL AND c.status IN ('cancelled','denied'))) ORDER BY c.rowid",
                    (identity.run_id,)).fetchall()
            for call in planned:
                if remaining() <= 0:
                    raise AdmissionDenied("FAILURE_DRAIN_UNVERIFIED")
                async with asyncio.timeout(remaining()):
                    await self.tools.cancel_planned(identity, call["id"])
            if not await self.tools.drain_run(identity, remaining()):
                raise AdmissionDenied("FAILURE_DRAIN_UNVERIFIED")
            with self.database.transaction() as tx:
                basis = self._barrier(tx, identity)
            return await commit_terminal(self.scheduler, self.store, coordinator=self.coordinator,
                messages=self.messages, policy=self.policy, identity=identity, basis=basis,
                evidence_document={"kind": "owned_failure.v1", "error_code": "CONTEXT_LIMIT_EXCEEDED",
                    "basis": basis, "projection_policy": self.policy.version},
                summary="Run failed: CONTEXT_LIMIT_EXCEEDED. Mandatory context exceeds the fixed capacity. "
                    "Execution has stopped; recorded work and usage are retained.",
                outcome="failed", barrier=lambda tx: self._barrier(tx, identity),
                prior=lambda tx: self._prior(tx, identity), terminal_graph=True)
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self.scheduler.health.storage_fault("FAILURE_STORAGE_UNAVAILABLE")
            raise
        except (AdmissionDenied, TimeoutError) as error:
            code = error.code if isinstance(error, AdmissionDenied) else "FAILURE_DRAIN_UNVERIFIED"
            try:
                with self.database.transaction() as tx:
                    run = self._run(tx, identity)
                    if (run["status"] == "recovering" and run["cancel_requested_at"] is None
                            and run["stop_reason"] == "CONTEXT_LIMIT_EXCEEDED" and code != "FAILURE_BASIS_CHANGED"):
                        tx.execute("UPDATE runs SET status='recovery_required',recovery_reason=?,version=version+1 WHERE id=?",
                            (code, identity.run_id))
                        _event(tx, identity.run_id, "run.status_changed", {"from": "recovering", "to": "recovery_required"},
                            _stamp(self.scheduler.clock()))
                        tx.commit()
            except (StorageError, sqlite3.DatabaseError):
                self.scheduler.health.storage_fault("FAILURE_STORAGE_UNAVAILABLE")
                raise
            raise AdmissionDenied(code) from error
