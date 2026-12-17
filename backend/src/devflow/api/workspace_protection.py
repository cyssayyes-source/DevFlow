"""Authenticated checkpoint listing and explicit conflict-safe rollback."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from contracts.validation import loads
from devflow.api.desktop import DesktopProtocolError, DesktopSession
from devflow.workspaces.models import WorkspaceError
from devflow.application.workspace_protection.service import WorkspaceProtectionService



_LIST = re.compile(r"/api/v2/workspaces/([A-Za-z0-9][A-Za-z0-9_-]{0,127})/checkpoints\Z")
_CLEANUP = re.compile(r"/api/v2/workspaces/([A-Za-z0-9][A-Za-z0-9_-]{0,127})/checkpoints/cleanup\Z")
_ROLLBACK = re.compile(
    r"/api/v2/workspaces/([A-Za-z0-9][A-Za-z0-9_-]{0,127})/checkpoints/"
    r"(checkpoint_[0-9a-f]{32})/rollback\Z")


def is_workspace_protection_path(path: str) -> bool:
    return "/checkpoints" in path and path.startswith("/api/v2/workspaces/")


def protection_error_response(error: Exception) -> tuple[int, bytes]:
    code = error.code if isinstance(error, (WorkspaceError, DesktopProtocolError)) else "INTERNAL_ERROR"
    if code in {"INVALID_REQUEST", "METHOD_NOT_ALLOWED"}:
        status = 400 if code == "INVALID_REQUEST" else 405
        return status, json.dumps({"error_code": code}, separators=(",", ":")).encode()
    status = (401 if code == "AUTHENTICATION_REQUIRED" else 404 if code in {
        "WORKSPACE_NOT_FOUND", "PROTECTION_CHECKPOINT_NOT_FOUND"} else 409 if code in {
        "WORKSPACE_BUSY", "WORKSPACE_IDENTITY_CHANGED", "FILE_PRECONDITION_CHANGED",
        "PROTECTION_OPERATION_CONFLICT", "PROTECTION_ROLLBACK_UNVERIFIED"} else 503 if code.startswith(
            "PROTECTION_") else 500)
    return status, json.dumps({"error_code": code}, separators=(",", ":")).encode()


class WorkspaceProtectionApi:
    def __init__(self, session: DesktopSession, protection: WorkspaceProtectionService) -> None:
        runtime = session.runtime
        if protection.transactions is not getattr(runtime, "database", None):
            raise ValueError("Workspace protection must use the original desktop database and session")
        self.session, self.protection = session, protection

    async def response(self, method: str, path: str, query: str, authorization: str | None,
                       body: bytes, last_event_id: str | None, idempotency_key: str | None) -> tuple[int, bytes]:
        self.session.authenticate(authorization)
        if not self.session.readiness(authorization)["admission_open"]:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        if last_event_id is not None:
            raise DesktopProtocolError("INVALID_REQUEST")
        match = _LIST.fullmatch(path)
        if match and method == "GET":
            with self.session.health.lifecycle.operation():
                if body:
                    raise DesktopProtocolError("INVALID_REQUEST")
                if query:
                    name, separator, value = query.partition("=")
                    if (not separator or name != "run_id" or "&" in value or "%" in value or "+"
                            in value or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", value)):
                        raise DesktopProtocolError("INVALID_REQUEST")
                    run_id = value
                else:
                    run_id = None
                return 200, json.dumps(self.protection.list_checkpoints(match[1], run_id),
                                       separators=(",", ":")).encode()
        if query:
            raise DesktopProtocolError("INVALID_REQUEST")
        cleanup = _CLEANUP.fullmatch(path)
        match = cleanup or _ROLLBACK.fullmatch(path)
        if match is None:
            raise DesktopProtocolError("NOT_FOUND")
        if method != "POST":
            raise DesktopProtocolError("METHOD_NOT_ALLOWED")
        if not idempotency_key or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", idempotency_key):
            raise DesktopProtocolError("INVALID_REQUEST")
        try:
            request: Any = loads(body.decode("utf-8", errors="strict"))
        except (UnicodeError, ValueError):
            raise DesktopProtocolError("INVALID_REQUEST") from None
        fields = {"root_identity"} if cleanup else {"run_id", "root_identity"}
        if (type(request) is not dict or set(request) != fields
                or any(type(request[key]) is not str or not request[key] for key in fields)):
            raise DesktopProtocolError("INVALID_REQUEST")
        with self.session.health.lifecycle.operation():
            if cleanup:
                result: dict[str, Any] = await asyncio.to_thread(
                    self.protection.retention.cleanup, match[1], request["root_identity"], idempotency_key,
                )
            else:
                result = await asyncio.to_thread(self.protection.rollback, match[1], request["run_id"],
                    match[2], request["root_identity"], idempotency_key)
        return 200, json.dumps(result, separators=(",", ":")).encode()
