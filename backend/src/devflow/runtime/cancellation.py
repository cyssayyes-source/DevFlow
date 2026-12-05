"""Cancel a current owner only after its original execution has retired."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import hashlib
import math
import sqlite3
from typing import Any, cast
from uuid import uuid4

from contracts.validation import loads, validate
from devflow.conversations.messages import MessageRepository
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation_dispositions import apply_dispositions, snapshot_dispositions
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.artifacts import ArtifactError
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.storage import IdempotencyConflict, StorageError
from devflow.runtime.scheduler import RunScheduler, _event, _stamp
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes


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
        self.database, self.registry = scheduler.database, SqliteArtifactRegistry(scheduler.database)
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
        validate("api.schema.json", {"expected_run_version": expected_run_version}, "VersionRequest", version=2)
        if not isinstance(idempotency_key, str) or not 1 <= len(idempotency_key) <= 128:
            raise ValueError("A bounded idempotency key is required")
        request = {"identity": asdict(identity), "expected_run_version": expected_run_version}
        try:
            with self.database.transaction() as tx:
                row = self._run(tx, identity)
                prior = tx.find_receipt("cancel:" + identity.run_id, idempotency_key, request)
                if prior is not None:
                    response = cast(dict[str, Any], prior.response_body)
                else:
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
        claim = tx.execute("SELECT * FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                            (identity.run_id, row["workspace_id"])).fetchone()
        if claim is None:
            raise AdmissionDenied("WORKSPACE_CLAIM_REQUIRED")
        facts: dict[str, Any] = {"identity": asdict(identity), "worker_id": self.scheduler.worker_id,
            "run": dict(row), "claim": dict(claim), "graph": self.coordinator.retirement_check(tx, identity),
            "models": self.models.retirement_check(tx, identity), "tools": self.tools.retirement_check(tx, identity)}
        processes = tx.execute("SELECT p.call_id,c.reservation_id,c.status,r.* FROM process_plans p "
            "JOIN tool_calls c ON c.id=p.call_id LEFT JOIN process_results r ON r.call_id=p.call_id "
            "WHERE p.run_id=? ORDER BY p.call_id", (identity.run_id,)).fetchall()
        for process in processes:
            if process["reservation_id"] is not None and (process["disposed"] != 1 or process["outcome"] in {None, "unknown"}):
                raise AdmissionDenied("CANCELLATION_PROCESS_UNSETTLED")
        files = tx.execute("SELECT f.* FROM file_changes f JOIN change_sets c ON c.id=f.change_set_id "
            "WHERE c.run_id=? ORDER BY f.id", (identity.run_id,)).fetchall()
        if any(row["status"] in {"planned", "started", "unknown"} for row in files):
            raise AdmissionDenied("CANCELLATION_FILE_UNSETTLED")
        account = tx.execute("SELECT * FROM budget_accounts WHERE run_id=?", (identity.run_id,)).fetchone()
        if account is not None and (account["reserved_tokens"] != 0 or account["reserved_seconds"] != 0):
            raise AdmissionDenied("CANCELLATION_BUDGET_UNSETTLED")
        facts.update(processes=[dict(row) for row in processes], files=[dict(row) for row in files],
            budget=None if account is None else dict(account), dispositions=snapshot_dispositions(tx, identity))
        if len(canonical_bytes(facts)) > 8 * 1024 * 1024:
            raise AdmissionDenied("CANCELLATION_EVIDENCE_TOO_LARGE")
        return facts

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
        if isinstance(timeout, bool) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Cancellation drain timeout must be in (0, 60]")
        with self.database.transaction() as tx:
            self._intent(tx, identity, command_id)
            prior = self._prior(tx, identity)
            if prior is not None:
                return prior
        task = self._settlements.get(identity)
        if task is None or task.done():
            task = asyncio.create_task(self._settle(identity, command_id, timeout))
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
                self.tools.drain_run(identity, remaining()), self.coordinator.drain_run(identity, remaining()),
                return_exceptions=True)
            for drained in drains:
                if isinstance(drained, BaseException):
                    raise drained
            if not drains[0] or not drains[2]:
                raise AdmissionDenied("CANCELLATION_DRAIN_UNVERIFIED")
            self.coordinator.confirm_retired(identity)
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
            evidence = await asyncio.to_thread(self.store.publish_raw, identity.run_id, canonical_bytes({
                "kind": "owned_cancellation.v1", "command_id": command_id, "basis": basis,
                "projection_policy": self.policy.version}))
            with self.database.transaction() as tx:
                if self._barrier(tx, identity) != basis:
                    raise AdmissionDenied("CANCELLATION_BASIS_CHANGED")
                self.registry.register(tx, evidence, kind="run_terminal_evidence", created_at=_stamp(self.scheduler.clock()))
                tx.commit()
            summary = "Run cancelled. Execution has stopped; recorded work and usage are retained."
            projection = await asyncio.to_thread(self.store.publish_projection, identity.run_id, summary.encode(),
                projection_rule_version=self.policy.projection_rule_version, source_artifact_id=evidence.reference.artifact_id)
            with self.database.transaction() as tx:
                prior = self._prior(tx, identity)
                if prior is not None:
                    return prior
                self._intent(tx, identity, command_id)
                if self._barrier(tx, identity) != basis:
                    raise AdmissionDenied("CANCELLATION_BASIS_CHANGED")
                now, message_id = _stamp(self.scheduler.clock()), "message_" + uuid4().hex
                self.registry.register(tx, evidence, kind="run_terminal_evidence", created_at=now)
                self.registry.register(tx, projection, kind="run_result", created_at=now)
                tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (identity.run_id,))
                run = basis["run"]
                if run["status"] != "cancelling":
                    tx.execute("UPDATE runs SET status='cancelling' WHERE id=?", (identity.run_id,))
                    _event(tx, identity.run_id, "run.status_changed", {"from": run["status"], "to": "cancelling"}, now)
                apply_dispositions(tx, identity, basis["dispositions"], evidence.reference.artifact_id, now)
                tx.execute("UPDATE runs SET status='cancelled',finished_at=?,recovery_reason=NULL WHERE id=?", (now, identity.run_id))
                self.messages.create(tx, {"id": message_id, "session_id": run["session_id"], "run_id": identity.run_id,
                    "role": "assistant", "status": "final", "version": 1, "content_ref": projection.reference.artifact_id,
                    "content_hash": hashlib.sha256(summary.encode()).hexdigest(), "content_offset": len(summary),
                    "created_at": now, "source_model_step_id": None, "source_attempt_id": None,
                    "source_input_entry_id": None, "based_input_seq": run["applied_input_seq"],
                    "context_revision": run["context_revision"], "usage_class": "run_result", "superseded_reason": None})
                tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message_id, identity.run_id))
                _event(tx, identity.run_id, "run.status_changed", {"from": "cancelling", "to": "cancelled"}, now)
                _event(tx, identity.run_id, "run.finished", {"status": "cancelled", "validation_status": "not_run",
                    "finished_at": now, "result_message_id": message_id}, now)
                if tx.execute("DELETE FROM workspace_claims WHERE run_id=? AND workspace_id=?",
                               (identity.run_id, run["workspace_id"])).rowcount != 1:
                    raise AdmissionDenied("WORKSPACE_CLAIM_CONFLICT")
                response = {"run_id": identity.run_id, "status": "cancelled", "result_message_id": message_id,
                            "evidence_ref": evidence.reference.artifact_id}
                tx.store_receipt("cancelled:" + identity.run_id, identity.run_id, {"identity": asdict(identity)}, 200, response, now)
                tx.commit()
            return response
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
