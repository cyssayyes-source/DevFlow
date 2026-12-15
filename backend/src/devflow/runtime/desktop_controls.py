"""Frozen same-Run commands through the original native execution family."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
import sqlite3
from typing import Any, Literal, cast

from contracts.api import validate_http_request
from contracts.logical_observation_v2 import validate_control_response
from contracts.validation import ContractError, loads
from devflow.infrastructure.sqlite import SqliteUnitOfWork, request_digest
from devflow.runtime.execution_owner import AgentExecutionOwner
from devflow.runtime.execution_shutdown import ExecutionShutdown
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.agent.state.ports import GraphIdentity, WaitBinding
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.queued_cancellation import cancel_never_started_in
from devflow.runtime.run_authorization import require_run_authorization
from devflow.application.common.errors import RunCreationError
from devflow.application.runs.projections import run_projection
from devflow.application.common.time import utc_timestamp
from devflow.tools.validation import canonical_bytes


_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
_OPERATIONS = frozenset({"pauseRun", "continueRun", "submitGuidance", "cancelRun", "answerQuestion", "decideApproval"})


class DesktopControls:
    """Control acceptance is a receipt, never a graph or process retirement proof."""

    def __init__(self, owner: AgentExecutionOwner, shutdown: ExecutionShutdown) -> None:
        owner._require_loop()
        if shutdown.owner is not owner:
            raise ValueError("Controls require the original shutdown owner")
        self.owner, self.shutdown = owner, shutdown
        self.scheduler, self.database = owner.scheduler, owner.scheduler.database

    def _run(self, tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row:
        row = tx.execute("SELECT r.*,c.config_snapshot,c.graph_version,c.state_schema_version FROM runs r "
            "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (run_id,)).fetchone()
        if row is None:
            raise AdmissionDenied("RUN_NOT_FOUND")
        return cast(sqlite3.Row, row)

    @staticmethod
    def _identity(row: sqlite3.Row) -> GraphIdentity:
        return GraphIdentity(row["id"], row["graph_thread_id"], row["execution_epoch"],
                             row["graph_version"], row["state_schema_version"])

    def _fresh(self, tx: SqliteUnitOfWork, run_id: str, *, stopping: bool = False) -> sqlite3.Row:
        if not stopping:
            if self.owner._closed:
                raise AdmissionDenied("EXECUTION_OWNER_CLOSED")
            self.scheduler.require_ready()
        require_run_authorization(tx, run_id, owner=self.scheduler.owner, require_native=True, allow_revoked=stopping)
        row = self._run(tx, run_id)
        if row["status"] not in _TERMINAL and row["execution_epoch"] > 0:
            handle = self.owner._handles.get(run_id)
            if handle is None or handle.identity != self._identity(row):
                raise AdmissionDenied("EXECUTION_RUN_NOT_OWNED")
        return row

    @staticmethod
    def _checked(operation: str, status: int, response: Any, *, run_id: str,
                 resource_id: str) -> dict[str, Any]:
        try:
            validate_control_response(operation, status, response)
            run = response if operation == "cancelRun" else response["run"]
            if run["id"] != run_id:
                raise ValueError("Receipt belongs to another Run")
            if operation == "answerQuestion" and response["input"]["question_id"] != resource_id:
                raise ValueError("Receipt belongs to another question")
            if operation == "decideApproval" and response["approval"]["id"] != resource_id:
                raise ValueError("Receipt belongs to another approval")
            if len(canonical_bytes(response)) > 4 * 1024 * 1024:
                raise ValueError("Receipt exceeds capacity")
            return cast(dict[str, Any], response)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
            raise StorageError("CONTROL_RECEIPT_CORRUPT") from error

    @staticmethod
    def _blocking(run: dict[str, Any]) -> list[str]:
        reasons = []
        if run["pause_status"] != "active":
            reasons.append("manual_pause")
        if run["status"] in ("waiting_input", "waiting_approval", "recovering", "recovery_required"):
            reasons.append(run["status"])
        if run["received_input_seq"] > run["applied_input_seq"]:
            reasons.append("pending_inputs")
        return reasons

    @staticmethod
    def _check_internal_receipt(tx: SqliteUnitOfWork, operation: str, scope: str,
                                key: str, request: dict[str, Any]) -> None:
        """Classify a pre-existing service receipt before its loader runs.

        A public replay cannot turn a malformed internal receipt into a fresh
        HTTP projection. Valid caller validation errors remain ContractError.
        """
        row = tx.execute("SELECT request_hash,response_status,response_body FROM command_receipts "
                         "WHERE scope=? AND idempotency_key=?", (scope, key)).fetchone()
        if row is None:
            return
        if row["request_hash"] != request_digest(request):
            raise IdempotencyConflict("Idempotency key is already bound to a different request")
        try:
            body = loads(row["response_body"])
            if row["response_status"] == 200:
                public_status = {"submitGuidance": 201, "answerQuestion": 202,
                                 "decideApproval": 202}[operation]
                validate_control_response(operation, public_status, body)
            elif (row["response_status"] != 409 or not isinstance(body, dict)
                  or type(body.get("error_code")) is not str or not body["error_code"]):
                raise ContractError("Internal interaction receipt is malformed")
        except (ContractError, TypeError, ValueError, KeyError, RecursionError) as error:
            raise StorageError("CONTROL_RECEIPT_CORRUPT") from error

    def _control(self, operation: str, run_id: str, request: dict[str, Any], key: str) -> tuple[int, dict[str, Any]]:
        scope = "desktop_control:" + operation + ":" + run_id
        with self.database.transaction() as tx:
            row = self._run(tx, run_id)
            try:
                prior = tx.find_receipt(scope, key, request)
            except IdempotencyConflict:
                raise
            except (ValueError, TypeError, KeyError) as error:
                raise StorageError("CONTROL_RECEIPT_CORRUPT") from error
            if prior is not None:
                return prior.response_status, self._checked(operation, prior.response_status, prior.response_body,
                    run_id=run_id, resource_id=run_id)
            internal_scope = ("pause:" + run_id if operation in {"pauseRun", "continueRun"}
                             else "cancel:" + run_id)
            if tx.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?",
                          (internal_scope, key)).fetchone() is not None:
                raise IdempotencyConflict("Idempotency key is already bound to an internal control")
            row = self._fresh(tx, run_id, stopping=operation == "cancelRun")
            if operation == "cancelRun":
                if row["version"] != request["expected_run_version"]:
                    raise AdmissionDenied("RUN_VERSION_CONFLICT")
                if row["status"] == "queued":
                    cancel_never_started_in(tx, row, now=utc_timestamp(self.scheduler.clock()), messages=self.shutdown.cancellation.messages)
                elif row["status"] not in _TERMINAL:
                    self.shutdown.cancellation.request_cancel_in(tx, self._identity(row),
                        expected_run_version=request["expected_run_version"], idempotency_key=key)
                status = 200 if row["status"] in _TERMINAL else 202
            else:
                action: Literal["pause", "continue"] = "pause" if operation == "pauseRun" else "continue"
                receipt = self.scheduler._set_pause_in(tx, PauseCommand(run_id,
                    request["expected_pause_generation"], key, action))
                status = 202 if receipt.pause_status == "requested" else 200
            row = self._run(tx, run_id)
            projection = run_projection(row, loads(row["config_snapshot"]))
            response = projection if operation == "cancelRun" else {
                "run": projection, "blocking_reasons": self._blocking(projection)}
            self._checked(operation, status, response, run_id=run_id, resource_id=run_id)
            tx.store_receipt(scope, key, request, status, response, utc_timestamp(self.scheduler.clock()))
            tx.commit()
            return status, response

    def _interaction(self, operation: str, resource: str, request: dict[str, Any], key: str) -> tuple[str, int, dict[str, Any]]:
        with self.database.transaction() as tx:
            if operation == "submitGuidance":
                run_id, binding = resource, None
            else:
                kind: Literal["question", "approval"] = "question" if operation == "answerQuestion" else "approval"
                table = "questions" if kind == "question" else "approvals"
                wait = tx.execute(f"SELECT run_id,revision FROM {table} WHERE id=?", (resource,)).fetchone()
                if wait is None:
                    raise AdmissionDenied(kind.upper() + "_NOT_FOUND")
                run_id = wait["run_id"]
                binding = WaitBinding(kind, resource, wait["revision"])
            identity = None if binding is None else self._identity(self._run(tx, run_id))
            if operation == "submitGuidance":
                self._check_internal_receipt(tx, operation, "input:" + run_id, key, request)
            elif binding is not None:
                scope = ("question:" if binding.kind == "question" else "approval:") + binding.wait_id
                self._check_internal_receipt(tx, operation, scope, key, request)

        def admit(tx: SqliteUnitOfWork) -> None:
            self._fresh(tx, run_id)

        # Existing services retain their exact receipt and intentional refusal
        # commits. The fresh-write gate runs inside that same business UoW.
        try:
            if operation == "submitGuidance":
                status = 201
                response = self.owner.inputs._guidance(run_id, request, idempotency_key=key, admit=admit)
            elif operation == "answerQuestion":
                assert binding is not None
                assert identity is not None
                status = 202
                response = self.owner.human._questions()._answer(identity, binding, request, idempotency_key=key, admit=admit)
            else:
                assert binding is not None
                assert identity is not None
                status = 202
                response = self.owner.human._decide(identity, binding, request, idempotency_key=key, admit=admit)
        except (AdmissionDenied, IdempotencyConflict):
            raise
        except ContractError:
            raise
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            raise StorageError("CONTROL_RECEIPT_CORRUPT") from error
        return run_id, status, self._checked(operation, status, response, run_id=run_id, resource_id=resource)

    def _signal(self, run_id: str) -> None:
        handle = self.owner._handles.get(run_id)
        if handle is not None:
            self.shutdown.cancellation.signal_stop(handle.identity)
            if handle.driver is not None:
                handle.driver.notify()

    async def execute(self, operation_id: str, resource_id: str, body: dict[str, Any], *,
                      idempotency_key: str) -> tuple[int, dict[str, Any]]:
        self.owner._require_loop()
        if operation_id not in _OPERATIONS:
            raise AdmissionDenied("CONTROL_OPERATION_UNSUPPORTED")
        validate_http_request(operation_id, body, headers={"Idempotency-Key": idempotency_key,
            "X-DevFlow-HITL-Version": "1"}, path_params={"id": resource_id}, version=2)
        request = loads(canonical_bytes(body).decode("utf-8"))

        async def perform() -> tuple[int, dict[str, Any]]:
            try:
                if operation_id in {"pauseRun", "continueRun", "cancelRun"}:
                    run_id = resource_id
                    status, response = self._control(operation_id, run_id, request, idempotency_key)
                else:
                    run_id, status, response = self._interaction(operation_id, resource_id, request, idempotency_key)
                handle = self.owner._handles.get(run_id)
                if operation_id == "cancelRun":
                    self._signal(run_id)
                    if (handle is not None and response["status"] == "cancelling"
                            and (handle.driver is None or handle.driver._task is None or handle.driver._task.done())):
                        async def settle() -> None:
                            try:
                                await self.shutdown.cancellation.settle_cancel(handle.identity, command_id=idempotency_key)
                            except AdmissionDenied:
                                pass
                        self.owner.spawn_control(settle, stopping=True)
                elif handle is not None and handle.driver is not None:
                    handle.driver.notify()
                return status, response
            except (RunCreationError, IdempotencyConflict):
                raise
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self.owner._fault()
                if operation_id == "cancelRun":
                    self._signal(resource_id)
                raise

        try:
            task = self.owner.spawn_control(perform, stopping=True)
        except AdmissionDenied:
            if operation_id == "cancelRun":
                self._signal(resource_id)
            raise
        return await asyncio.shield(task)
