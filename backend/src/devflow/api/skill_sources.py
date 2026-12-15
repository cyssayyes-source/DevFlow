"""Authenticated management of explicitly selected local Skill roots."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

from contracts.validation import loads
from devflow.api.desktop import DesktopProtocolError, DesktopSession
from devflow.application.skills.errors import SkillSourceConflict
from devflow.application.skills.models import SkillSourceRegistration
from devflow.application.skills.ports import SkillSourceStore
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.workspaces.models import WorkspaceError
from devflow.application.common.errors import StorageError
from devflow.skills.registry import SkillSourceRegistry


CAPABILITY = "skill-sources.v1"
_PREFIX = "/api/v2/skills/sources"
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
_WORKSPACE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")


def is_skill_sources_path(path: str) -> bool:
    return path == _PREFIX or path.startswith(_PREFIX + "/")


def _json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def skill_sources_error(error: Exception) -> tuple[int, bytes]:
    if isinstance(error, SkillSourceConflict):
        status, code = 409, "SKILL_SOURCE_VERSION_CONFLICT"
    elif isinstance(error, (StorageError, sqlite3.DatabaseError, OSError)):
        status, code = 503, "SERVICE_UNAVAILABLE"
    elif isinstance(error, DesktopProtocolError):
        status, code = {
            "AUTHENTICATION_REQUIRED": (401, "AUTHENTICATION_REQUIRED"),
            "NOT_FOUND": (404, "NOT_FOUND"),
            "METHOD_NOT_ALLOWED": (405, "METHOD_NOT_ALLOWED"),
            "INVALID_REQUEST": (400, "INVALID_REQUEST"),
            "SERVICE_UNAVAILABLE": (503, "SERVICE_UNAVAILABLE"),
        }.get(error.code, (400, error.code))
    elif isinstance(error, WorkspaceError):
        status, code = 409 if error.code == "SKILL_ROOT_CHANGED" else 422, error.code
    elif isinstance(error, (ValueError, TypeError)):
        status, code = 422, "INVALID_REQUEST"
    else:
        status, code = 500, "INTERNAL_ERROR"
    return status, _json({"error_code": code})


def _view(item: SkillSourceRegistration) -> dict[str, Any]:
    return {"source_id": item.source_id, "scope": item.scope, "workspace_id": item.workspace_id,
            "root_name": item.root_path.replace("\\", "/").rstrip("/").split("/")[-1],
            "enabled": item.enabled, "config_version": item.config_version}


class SkillSourcesApi:
    """Only management calls can register roots; model tools receive source IDs."""

    def __init__(self, session: DesktopSession, registry: SkillSourceRegistry) -> None:
        store = registry.store
        runtime = session.runtime
        if not isinstance(runtime, DesktopLifecycle) or runtime.database is not store.database:
            raise ValueError("Skill sources must use the original desktop database and session")
        self.session, self.store = session, store
        self.registry = registry
        self._runtime = runtime

    async def response(self, method: str, path: str, query: str, authorization: str | None,
                       body: bytes, last_event_id: str | None) -> tuple[int, bytes]:
        self.session.authenticate(authorization)
        if CAPABILITY not in self.session.capabilities or self._runtime.database is not self.store.database:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        if not self.session.readiness(authorization)["admission_open"]:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        if last_event_id is not None:
            raise DesktopProtocolError("INVALID_REQUEST")
        if method == "GET" and path == _PREFIX:
            parts = query.split("&") if query else []
            parameters = {}
            for part in parts:
                key, separator, value = part.partition("=")
                if not separator or key in parameters:
                    raise DesktopProtocolError("INVALID_REQUEST")
                parameters[key] = value
            if body or set(parameters) not in ({}, {"include_disabled"}, {"workspace_id"},
                                                {"workspace_id", "include_disabled"}):
                raise DesktopProtocolError("INVALID_REQUEST")
            workspace_id = parameters.get("workspace_id")
            if workspace_id is not None and _WORKSPACE.fullmatch(workspace_id) is None:
                raise DesktopProtocolError("INVALID_REQUEST")
            include_disabled = parameters.get("include_disabled", "0")
            if include_disabled not in {"0", "1"}:
                raise DesktopProtocolError("INVALID_REQUEST")
            with self.session.health.lifecycle.operation():
                sources = (self.store.user_sources(include_disabled=include_disabled == "1")
                           if workspace_id is None else self.store.for_workspace(
                               workspace_id, include_disabled=include_disabled == "1"))
                return 200, _json({"sources": [_view(item) for item in sources]})
        if method != "POST" or path not in {_PREFIX + "/register", _PREFIX + "/set-enabled"}:
            raise DesktopProtocolError("METHOD_NOT_ALLOWED" if path.startswith(_PREFIX) else "NOT_FOUND")
        if query:
            raise DesktopProtocolError("INVALID_REQUEST")
        try:
            request = loads(body.decode("utf-8", errors="strict"))
        except (UnicodeError, ValueError):
            raise DesktopProtocolError("INVALID_REQUEST") from None
        if type(request) is not dict:
            raise DesktopProtocolError("INVALID_REQUEST")
        with self.session.health.lifecycle.operation():
            if path.endswith("/register"):
                required = {"source_id", "scope", "workspace_id", "root_path", "expected_version"}
                if set(request) != required:
                    raise DesktopProtocolError("INVALID_REQUEST")
                if (type(request["source_id"]) is not str or _ID.fullmatch(request["source_id"]) is None
                        or type(request["scope"]) is not str or request["scope"] not in {"user", "workspace"}
                        or request["workspace_id"] is not None and type(request["workspace_id"]) is not str
                        or type(request["root_path"]) is not str
                        or request["expected_version"] is not None
                           and type(request["expected_version"]) is not int):
                    raise DesktopProtocolError("INVALID_REQUEST")
                item = self.registry.register(source_id=request["source_id"], scope=request["scope"],
                    workspace_id=request["workspace_id"], root_path=request["root_path"],
                    created_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                    expected_version=request["expected_version"])
            else:
                if set(request) != {"source_id", "enabled", "expected_version"}:
                    raise DesktopProtocolError("INVALID_REQUEST")
                if (type(request["source_id"]) is not str or _ID.fullmatch(request["source_id"]) is None
                        or type(request["enabled"]) is not bool
                        or type(request["expected_version"]) is not int):
                    raise DesktopProtocolError("INVALID_REQUEST")
                item = self.registry.set_enabled(request["source_id"], enabled=request["enabled"],
                    expected_version=request["expected_version"],
                    updated_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"))
        return 200, _json({"source": _view(item)})
