"""Authenticated workspace unittest settings over the original data domain."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict
import sqlite3
from typing import TYPE_CHECKING, Any, TypeVar

from contracts.validation import ContractError, loads
from contracts.workspace_validation_v1 import (
    CONTRACT_VERSION, workspace_validation_from_json, workspace_validation_to_json,
)
from devflow.api.desktop import DesktopProtocolError, DesktopSession
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import ArtifactError
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.ports.validation_facts import EnvironmentSelection, ManifestSelection, ValidationLimits
from devflow.runtime.workspace_validation import UnittestScope, WorkspaceValidationPolicies, WorkspaceValidationPolicy

if TYPE_CHECKING:
    from devflow.runtime.execution_owner import AgentExecutionOwner


CAPABILITY = CONTRACT_VERSION
PREFIX = "/workspace-validation/v1/"
_REQUESTS = {"get": "GetRequest", "configure": "ConfigureRequest"}
_T = TypeVar("_T")


def is_workspace_validation_path(path: str) -> bool:
    return path == PREFIX[:-1] or path.startswith(PREFIX)


def workspace_validation_error(error: Exception) -> tuple[int, bytes]:
    code, status = "INTERNAL_ERROR", 500
    if isinstance(error, IdempotencyConflict):
        code, status = "VALIDATION_POLICY_REQUEST_CONFLICT", 409
    elif isinstance(error, (StorageError, sqlite3.DatabaseError, ArtifactError, OSError)):
        code, status = "SERVICE_UNAVAILABLE", 503
    elif isinstance(error, (DesktopProtocolError, AdmissionDenied)):
        code = error.code
        if code in {"VALIDATION_POLICY_VERSION_CONFLICT", "VALIDATION_INSTANCE_CHANGED"}:
            status = 409
        elif code in {"AUTHENTICATION_REQUIRED", "NOT_FOUND", "METHOD_NOT_ALLOWED", "INVALID_REQUEST", "WORKSPACE_NOT_AVAILABLE"}:
            status = {"AUTHENTICATION_REQUIRED": 401, "NOT_FOUND": 404, "METHOD_NOT_ALLOWED": 405,
                      "INVALID_REQUEST": 422, "WORKSPACE_NOT_AVAILABLE": 404}[code]
        elif code in {"VALIDATION_POLICY_INVALID", "VALIDATION_POLICY_LIMIT", "VALIDATION_REQUIRED_SCOPES_INVALID"}:
            code, status = "INVALID_REQUEST", 422
        else:
            code, status = "SERVICE_UNAVAILABLE", 503
    elif isinstance(error, (ContractError, ValueError, TypeError)):
        code, status = "INVALID_REQUEST", 422
    return status, workspace_validation_to_json("Error", {"error_code": code})


def _scope(value: dict[str, Any]) -> UnittestScope:
    selection, environment = value["selection"], value["environment"]
    return UnittestScope(**{**value,
        "selection": ManifestSelection(selection["scope_id"], tuple(selection["roots"]),
            tuple(selection["required_files"]), tuple(selection["excluded_roots"]), selection["version"]),
        "environment": EnvironmentSelection(tuple(environment["distributions"]), tuple(environment["environment_names"]),
            tuple(tuple(item) for item in environment["configuration"]), environment["version"]),
        "limits": ValidationLimits(**value["limits"])})


async def _worker(work: Callable[[], _T]) -> _T:
    task = asyncio.create_task(asyncio.to_thread(work))
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


class WorkspaceValidationApi:
    def __init__(self, session: DesktopSession, policies: WorkspaceValidationPolicies, *,
                 owner: AgentExecutionOwner | None = None) -> None:
        runtime, scheduler = session._runtime, policies.scheduler
        if (not isinstance(runtime, DesktopLifecycle) or runtime.database is not policies.database
                or runtime.lease is not scheduler.lease or session._health is not scheduler.health
                or not isinstance(policies.store._registry, SqliteArtifactRegistry)
                or policies.store._registry._database is not policies.database
                or policies.store._root.resolve() != runtime.lease.directory.resolve() / "artifacts"
                or owner is not None and (owner.scheduler is not scheduler or owner.store is not policies.store)):
            raise ValueError("Validation settings require the original desktop stores, lease and owner")
        self.session, self.policies, self._owner = session, policies, owner

    async def response(self, method: str, path: str, query: str, authorization: str | None,
                       body: bytes, last_event_id: str | None) -> tuple[int, bytes]:
        self.session.authenticate(authorization)
        if CAPABILITY not in self.session._capabilities:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        operation = path.removeprefix(PREFIX)
        if not path.startswith(PREFIX) or operation not in _REQUESTS:
            raise DesktopProtocolError("NOT_FOUND")
        if method != "POST":
            raise DesktopProtocolError("METHOD_NOT_ALLOWED")
        if query or last_event_id is not None:
            raise DesktopProtocolError("INVALID_REQUEST")
        request: dict[str, Any] = workspace_validation_from_json(_REQUESTS[operation], body)
        if request["instance_id"] != self.session._instance_id:
            raise AdmissionDenied("VALIDATION_INSTANCE_CHANGED")
        if operation == "configure" and not self.session.readiness(authorization)["admission_open"]:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        if self._owner is not None:
            return await asyncio.shield(self._owner.spawn_control(lambda: self._dispatch(operation, request)))
        return await self._dispatch(operation, request)

    async def _dispatch(self, operation: str, request: dict[str, Any]) -> tuple[int, bytes]:
        try:
            with self.session._health.lifecycle.operation():
                return await _worker(lambda: self._settings(operation, request))
        except IdempotencyConflict:
            raise
        except (StorageError, sqlite3.DatabaseError, ArtifactError, OSError):
            self.session._health.storage_fault("VALIDATION_SETTINGS_STORAGE_FAILED")
            raise

    def _settings(self, operation: str, request: dict[str, Any]) -> tuple[int, bytes]:
        self.policies.scheduler._ready()
        with self.policies.database.snapshot() as db:
            exists = db.execute("SELECT 1 FROM workspaces WHERE id=?", (request["workspace_id"],)).fetchone()
        if exists is None:
            raise AdmissionDenied("WORKSPACE_NOT_AVAILABLE")
        record: WorkspaceValidationPolicy | None
        if operation == "configure":
            record = self.policies.configure(request["workspace_id"], tuple(_scope(value) for value in request["scopes"]),
                expected_version=request["expected_version"], idempotency_key=request["idempotency_key"])
        else:
            record = self.policies.current(request["workspace_id"])
        # Round-trip canonical bytes detach all nested immutable DTO tuples for JSON.
        value = None if record is None else loads(self._record_bytes(record))
        return 200, workspace_validation_to_json("SettingsResult", {
            "contract_version": CONTRACT_VERSION, "instance_id": self.session._instance_id,
            "workspace_id": request["workspace_id"], "record": value})

    @staticmethod
    def _record_bytes(record: WorkspaceValidationPolicy) -> bytes:
        from devflow.runtime.validation_records import _encoded

        try:
            raw = _encoded(asdict(record))
            workspace_validation_from_json("PolicyRecord", raw)
            return raw
        except (ContractError, ValueError, TypeError, KeyError) as error:
            raise StorageError("VALIDATION_POLICY_RECORD_CORRUPT") from error
