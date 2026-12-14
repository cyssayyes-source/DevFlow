"""Authenticated main-only local model management, never Run execution."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import sqlite3
from time import monotonic
from typing import TYPE_CHECKING, Any, TypeVar

from contracts.local_index_v1 import CONTRACT_VERSION, local_index_from_json, local_index_to_json
from contracts.validation import ContractError
from devflow.api.desktop import DesktopProtocolError, DesktopSession
from devflow.infrastructure.private_directory import PrivateDirectoryError
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.local_index_management import LocalIndexManagement
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import ArtifactError
from devflow.application.common.errors import StorageError
from devflow.tools.executor import ExecutionControl

if TYPE_CHECKING:
    from devflow.runtime.execution_owner import AgentExecutionOwner


CAPABILITY = CONTRACT_VERSION
PREFIX = "/local-index/v1/"
_REQUESTS = {"status": "StatusRequest", "set-enabled": "SetEnabledRequest",
    "select-model": "SelectModelRequest", "download": "DownloadRequest", "cancel-download": "CancelRequest"}
_REFUSALS = frozenset({"INDEX_MANAGEMENT_BUSY", "INDEX_SETTINGS_REVISION_CONFLICT", "INDEX_INSTANCE_CHANGED"})
_PUBLIC_ERRORS = frozenset({"INDEX_MODEL_NOT_READY", "INDEX_MODEL_MISMATCH", "INDEX_PROFILE_MISMATCH",
    "INDEX_SETTINGS_INVALID", "INDEX_DOWNLOAD_CONFIRMATION_REQUIRED", "INDEX_DOWNLOAD_ORIGIN_DENIED",
    "INDEX_DOWNLOAD_RESPONSE_INVALID", "INDEX_DOWNLOAD_SIZE_MISMATCH", "INDEX_DOWNLOAD_DIGEST_MISMATCH",
    "INDEX_DOWNLOAD_FAILED", "TOOL_TIMEOUT", "TOOL_CANCELLED"})
_T = TypeVar("_T")


def is_local_index_path(path: str) -> bool:
    return path == PREFIX[:-1] or path.startswith(PREFIX)


def local_index_error(error: Exception) -> tuple[int, bytes]:
    code, status = "INTERNAL_ERROR", 500
    if isinstance(error, (StorageError, sqlite3.DatabaseError, ArtifactError, OSError, PrivateDirectoryError)):
        code, status = "SERVICE_UNAVAILABLE", 503
    elif isinstance(error, (DesktopProtocolError, AdmissionDenied, ContractError)):
        code = error.code
        if code in _REFUSALS:
            status = 409
        elif code in _PUBLIC_ERRORS:
            status = 422 if code != "INDEX_DOWNLOAD_FAILED" else 503
        elif code in {"AUTHENTICATION_REQUIRED", "NOT_FOUND", "METHOD_NOT_ALLOWED", "INVALID_REQUEST"}:
            status = {"AUTHENTICATION_REQUIRED": 401, "NOT_FOUND": 404, "METHOD_NOT_ALLOWED": 405, "INVALID_REQUEST": 422}[code]
        elif isinstance(error, ContractError):
            code, status = "INVALID_REQUEST", 422
        else:
            code, status = "SERVICE_UNAVAILABLE", 503
    elif isinstance(error, (TypeError, ValueError)):
        code, status = "INVALID_REQUEST", 422
    return status, local_index_to_json("Error", {"error_code": code})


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


class LocalIndexApi:
    """Use the original authenticated desktop session, instance, data lease and owner."""

    def __init__(self, session: DesktopSession, management: LocalIndexManagement, *,
                 owner: AgentExecutionOwner | None = None) -> None:
        runtime = session._runtime
        if (not isinstance(runtime, DesktopLifecycle) or runtime.database is not management.service.database
                or management._require_held != runtime.lease.require_held
                or owner is not None and (owner.scheduler.database is not runtime.database
                    or owner.scheduler.health is not session._health or owner.scheduler.lease is not runtime.lease)):
            raise ValueError("Index management requires the original desktop data domain and owner")
        self.session, self.management, self._owner, self._runtime = session, management, owner, runtime

    def _stopping(self) -> bool:
        try:
            self._runtime.lease.require_held()
        except StorageError:
            return True
        return self.session._health.snapshot().status != "healthy"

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
        request: dict[str, Any] = local_index_from_json(_REQUESTS[operation], body)
        if request["instance_id"] != self.session._instance_id:
            raise AdmissionDenied("INDEX_INSTANCE_CHANGED")
        if operation in {"set-enabled", "select-model", "download"} and not self.session.readiness(authorization)["admission_open"]:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        if self._owner is not None:
            return await asyncio.shield(self._owner.spawn_control(lambda: self._dispatch(operation, request)))
        return await self._dispatch(operation, request)

    async def _dispatch(self, operation: str, request: dict[str, Any]) -> tuple[int, bytes]:
        try:
            with self.session._health.lifecycle.operation():
                control = ExecutionControl(monotonic() + (1800 if operation == "download" else 120), self._stopping)
                revision = request.get("expected_settings_revision")
                if operation == "download":
                    status = await self.management.download(confirmed=request["confirmed"], control=control,
                        expected_revision=revision)
                elif operation == "select-model":
                    status = await _worker(lambda: self.management.select_model(request["native_selected_path"],
                        control=control, expected_revision=revision))
                elif operation == "set-enabled":
                    status = await _worker(lambda: self.management.set_enabled(request["enabled"], expected_revision=revision))
                elif operation == "cancel-download":
                    status = await _worker(self.management.cancel_download)
                else:
                    status = await _worker(self.management.status)
                return 200, local_index_to_json("StatusResult", {"contract_version": CONTRACT_VERSION,
                    "instance_id": self.session._instance_id, "status": status})
        except (StorageError, sqlite3.DatabaseError, ArtifactError, OSError, PrivateDirectoryError):
            self.session._health.storage_fault("LOCAL_INDEX_MANAGEMENT_STORAGE_FAILED")
            raise
