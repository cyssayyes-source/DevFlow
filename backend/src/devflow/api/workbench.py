"""Authenticated workbench metadata routes; no Run dispatch capability."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import re
import sqlite3
from typing import Any
from urllib.parse import parse_qsl

from contracts.api import validate_http_request, validate_http_response
from contracts.validation import ContractError, loads
from contracts.workbench_v1 import validate_workbench, workbench_to_json
from devflow.conversations.service import ConversationService
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.serialization import canonical_json
from devflow.infrastructure.write_barrier import WriteBarrierError
from devflow.application.common.health import HealthCapability
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.workspaces.models import WorkspaceError
from devflow.application.common.errors import QueryError
from devflow.runtime.workbench import WorkbenchQueries
from devflow.workspaces.service import WorkspaceRoot, WorkspaceService


_WORKSPACES = "/api/v2/workspaces"
_SESSIONS = "/api/v2/sessions"
_DISCOVERY = "/workbench/v1/workspaces"
_DECIMAL = re.compile(r"(?:0|[1-9][0-9]{0,2})\Z")
_WORKSPACE_ERRORS = frozenset({
    "WORKSPACE_CONFLICT", "WORKSPACE_NOT_FOUND", "WORKSPACE_IDENTITY_UNAVAILABLE",
    "WORKSPACE_ROOT_PROTECTED", "WORKSPACE_ROOT_INVALID", "PATH_INVALID",
    "PATH_NOT_FOUND", "PATH_ALIAS_REJECTED", "PATH_OUTSIDE_WORKSPACE",
    "PATH_REPARSE_POINT", "PATH_IDENTITY_CHANGED", "EXECUTION_CAPABILITY_UNAVAILABLE",
})


@dataclass(frozen=True, slots=True)
class WorkbenchRequest:
    operation: str
    body: dict[str, Any] | None
    query: dict[str, Any]


def is_workbench_path(path: str) -> bool:
    return path in {_WORKSPACES, _SESSIONS} or path == "/workbench/v1" or path.startswith("/workbench/v1/")


def parse_workbench(method: str, path: str, query: str, body: bytes,
                    last_event_id: str | None) -> WorkbenchRequest:
    routes = {
        (_WORKSPACES, "POST"): "createWorkspace", (_SESSIONS, "POST"): "createSession",
        (_SESSIONS, "GET"): "listSessions", (_DISCOVERY, "GET"): "listWorkspaces",
    }
    if path not in {_WORKSPACES, _SESSIONS, _DISCOVERY}:
        raise QueryError("NOT_FOUND")
    operation = routes.get((path, method))
    if operation is None:
        raise QueryError("METHOD_NOT_ALLOWED")
    try:
        if last_event_id is not None or "%" in query or "+" in query:
            raise ValueError
        items = parse_qsl(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
        decoded: dict[str, Any] = dict(items)
        if len(decoded) != len(items):
            raise ValueError
        if "limit" in decoded:
            if not _DECIMAL.fullmatch(decoded["limit"]):
                raise ValueError
            decoded["limit"] = int(decoded["limit"])
        document = None
        if method == "POST":
            if len(body) > 16384:
                raise ValueError
            document = loads(body.decode("utf-8", errors="strict"))
            if type(document) is not dict:
                raise ValueError
        elif body:
            raise ValueError
        if operation == "listWorkspaces":
            validate_workbench("ListWorkspacesQuery", decoded)
        else:
            validate_http_request(operation, document, query=decoded, version=2)
    except (ValueError, UnicodeError, ContractError):
        raise QueryError("INVALID_REQUEST") from None
    return WorkbenchRequest(operation, document, decoded)


def workbench_error_code(error: Exception) -> str:
    if isinstance(error, WorkspaceError):
        return error.code if error.code in _WORKSPACE_ERRORS else "WORKSPACE_UNAVAILABLE"
    if isinstance(error, AdmissionDenied):
        return error.code if error.code in {"BACKEND_NOT_READY", "ADMISSION_CLOSED", "LIFECYCLE_INGRESS_CLOSED"} else "SERVICE_UNAVAILABLE"
    if isinstance(error, WriteBarrierError):
        return "ADMISSION_CLOSED"
    if isinstance(error, QueryError):
        return error.code
    if isinstance(error, (sqlite3.DatabaseError, StorageError)):
        return "SERVICE_UNAVAILABLE"
    if isinstance(error, (ContractError, ValueError)):
        return "INVALID_REQUEST"
    return "INTERNAL_ERROR"


class WorkbenchApi:
    def __init__(self, database: SqliteDatabase, health: HealthCapability, *,
                 observe_root: Callable[[str], WorkspaceRoot]) -> None:
        self._workspaces = WorkspaceService(database, observe_root=observe_root, health=health)
        self._conversations = ConversationService(database, health=health)
        self._queries = WorkbenchQueries(database, health=health)

    def response(self, request: WorkbenchRequest) -> tuple[int, bytes]:
        if request.operation == "listWorkspaces":
            return 200, workbench_to_json("WorkspacePage", self._queries.workspaces(**request.query))
        if request.operation == "listSessions":
            result = self._queries.sessions(**request.query)
            status = 200
        elif request.operation == "createWorkspace" and request.body is not None:
            result = self._workspaces.create(**request.body)
            status = 201
        elif request.operation == "createSession" and request.body is not None:
            result = self._conversations.create_session(**request.body)
            status = 201
        else:
            raise QueryError("INVALID_REQUEST")
        validate_http_response(request.operation, status, result, version=2)
        document = canonical_json(result).encode("utf-8")
        if len(document) > 4 * 1024 * 1024:
            raise QueryError("PAYLOAD_TOO_LARGE")
        return status, document
