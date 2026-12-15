"""Explicit memory management over the authenticated desktop channel."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
import json
import sqlite3
from typing import Any

from contracts.validation import loads
from devflow.api.desktop import DesktopProtocolError, DesktopSession
from devflow.application.memory.models import MemoryAccess, MemoryCandidate, MemoryDetails, MemoryRecord, MemoryScope`r`nfrom devflow.application.memory.policy import MemoryConflict, MemoryIntentRequired, MemoryNotFound, MemoryScopeError, SensitiveMemoryError`r`nfrom devflow.application.memory.service import MemoryService`r`nfrom devflow.memory.candidates import MemoryCandidateService, SAVING_ACTIONS`r`nfrom devflow.memory.candidates import SAVING_ACTIONS
from devflow.memory.workspace_version import WorkspaceMemoryVersions
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict, StorageError


CAPABILITY = "memory.v1"
CANDIDATE_CAPABILITY = "memory-candidates.v1"
PREFIX = "/memory/v1/"
# Covers the largest valid body even with non-BMP characters encoded as surrogate pairs.
MAX_REQUEST_BYTES = 72 * 1024
_LOCAL_PROFILE = "desktop_owner"
_REQUIRED: dict[str, dict[str, type]] = {
    "get": {"memory_id": str},
    "list": {},
    "search": {"query": str},
    "save": {"kind": str, "details": dict, "idempotency_key": str},
    "revise": {"memory_id": str, "expected_revision": int, "details": dict, "idempotency_key": str},
    "revoke": {"memory_id": str, "expected_revision": int},
    "forget": {"memory_id": str},
    "set-recall": {"enabled": bool, "idempotency_key": str},
    "candidate-propose": {"run_id": str, "details": dict, "source_paths": list},
    "candidate-list": {},
    "candidate-review": {"candidate_id": str, "action": str, "idempotency_key": str},
    "candidate-origin": {"memory_id": str, "revision": int},
}
_OPTIONAL: dict[str, dict[str, type]] = {
    "get": {"revision": int},
    "list": {"include_inactive": bool, "limit": int},
    "search": {"limit": int},
    "candidate-list": {"limit": int},
    "candidate-review": {"edited": dict},
}
_WRITES = frozenset({"save", "revise", "revoke", "forget", "set-recall", "candidate-propose", "candidate-review"})


def is_memory_path(path: str) -> bool:
    return path == PREFIX[:-1] or path.startswith(PREFIX)


def _json(document: dict[str, Any]) -> bytes:
    return json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def memory_error(error: Exception) -> tuple[int, bytes]:
    if isinstance(error, (MemoryConflict, IdempotencyConflict)):
        status, code = 409, "MEMORY_CONFLICT"
    elif isinstance(error, (MemoryScopeError, MemoryNotFound)):
        status, code = 404, "MEMORY_NOT_AVAILABLE"
    elif isinstance(error, SensitiveMemoryError):
        status, code = 422, "SENSITIVE_MEMORY"
    elif isinstance(error, MemoryIntentRequired):
        status, code = 422, "MEMORY_INTENT_REQUIRED"
    elif isinstance(error, (StorageError, sqlite3.DatabaseError, OSError, AdmissionDenied)):
        status, code = 503, "SERVICE_UNAVAILABLE"
    elif isinstance(error, DesktopProtocolError):
        status, code = {
            "AUTHENTICATION_REQUIRED": (401, "AUTHENTICATION_REQUIRED"),
            "NOT_FOUND": (404, "NOT_FOUND"),
            "METHOD_NOT_ALLOWED": (405, "METHOD_NOT_ALLOWED"),
            "MEMORY_INSTANCE_CHANGED": (409, "MEMORY_INSTANCE_CHANGED"),
        }.get(error.code, (503, "SERVICE_UNAVAILABLE"))
    elif isinstance(error, (ValueError, OverflowError)):
        status, code = 422, "INVALID_REQUEST"
    else:
        status, code = 500, "INTERNAL_ERROR"
    return status, _json({"error_code": code})


def _fields(value: object, required: dict[str, type], optional: dict[str, type]) -> dict[str, Any]:
    allowed = required | optional
    if (not isinstance(value, dict) or not required.keys() <= value.keys()
            or any(type(item) is not allowed.get(key) for key, item in value.items())):
        raise ValueError("Invalid memory request fields")
    return value


def _details(value: object) -> MemoryDetails:
    fields = _fields(value, {"title": str, "content": str},
                     {"keywords": str, "applies_when": str, "expires_at": str}).copy()
    if "expires_at" in fields:
        fields["expires_at"] = datetime.fromisoformat(fields["expires_at"])
    return MemoryDetails(**fields)


def _record(record: MemoryRecord) -> dict[str, Any]:
    value = asdict(record)
    for field in ("created_at", "updated_at", "expires_at", "verified_at"):
        if value[field] is not None:
            value[field] = value[field].isoformat()
    return value


def _candidate(candidate: MemoryCandidate) -> dict[str, Any]:
    value = asdict(candidate)
    value["created_at"] = candidate.created_at.isoformat()
    if candidate.details is not None and candidate.details.expires_at is not None:
        value["details"]["expires_at"] = candidate.details.expires_at.isoformat()
    return value


class MemoryApi:
    def __init__(self, session: DesktopSession, lifecycle: DesktopLifecycle, *,
                 versions: WorkspaceMemoryVersions | None = None,
                 records: Callable[[MemoryAccess], MemoryService],
                 candidates: Callable[[MemoryAccess], MemoryCandidateService]) -> None:
        if session.runtime is not lifecycle or session.health is not lifecycle.health:
            raise ValueError("Memory management requires the original desktop data domain")
        self.session, self._lifecycle, self._versions = session, lifecycle, versions
        self._records, self._candidates = records, candidates

    async def response(self, method: str, path: str, query: str, authorization: str | None,
                       body: bytes, last_event_id: str | None) -> tuple[int, bytes]:
        await asyncio.to_thread(self.session.authenticate, authorization)
        if CAPABILITY not in self.session.capabilities:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        operation = path.removeprefix(PREFIX)
        if not path.startswith(PREFIX) or operation not in _REQUIRED:
            raise DesktopProtocolError("NOT_FOUND")
        if operation.startswith("candidate-") and (
            self._versions is None or CANDIDATE_CAPABILITY not in self.session.capabilities
        ):
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        if method != "POST":
            raise DesktopProtocolError("METHOD_NOT_ALLOWED")
        if query or last_event_id is not None or len(body) > MAX_REQUEST_BYTES:
            raise ValueError("Invalid memory request")
        writes = operation in _WRITES
        required = {"instance_id": str, "scope": str} | _REQUIRED[operation]
        if writes:
            required["user_intent"] = bool
        request = _fields(loads(body.decode("utf-8")), required,
                          {"workspace_id": str} | _OPTIONAL.get(operation, {}))
        if request.pop("instance_id") != self.session.instance_id:
            raise DesktopProtocolError("MEMORY_INSTANCE_CHANGED")
        if writes and request["user_intent"] is not True:
            raise MemoryIntentRequired("Memory changes require explicit user intent")
        scope_type, workspace = request.pop("scope"), request.pop("workspace_id", None)
        if scope_type == "user" and workspace is None:
            # Each leased desktop data directory has exactly one authenticated owner.
            scope = MemoryScope("user", _LOCAL_PROFILE)
            access = MemoryAccess(user_id=_LOCAL_PROFILE)
        elif scope_type == "workspace" and workspace is not None:
            # The owner can manage registered workspaces in this database.
            # MemoryService verifies existence inside the same read/write transaction.
            scope = MemoryScope("workspace", workspace)
            access = MemoryAccess(workspace_ids=frozenset({workspace}))
        else:
            raise ValueError("Invalid memory scope")
        for field in ("details", "edited"):
            if field in request:
                request[field] = _details(request[field])

        async def run() -> tuple[int, bytes]:
            return await asyncio.to_thread(self._dispatch, operation, scope, access, request, authorization)

        return await asyncio.shield(self._lifecycle.health.lifecycle.spawn(run))

    def _dispatch(self, operation: str, scope: MemoryScope, access: MemoryAccess,
                  request: dict[str, Any], authorization: str | None) -> tuple[int, bytes]:
        try:
            if not self.session.readiness(authorization)["admission_open"]:
                raise DesktopProtocolError("SERVICE_UNAVAILABLE")
            if operation.startswith("candidate-"):
                candidates = self._candidates(access)
                status, result = self._apply_candidate(candidates, operation, scope, request)
            else:
                service = self._records(access)
                status, result = self._apply(service, operation, scope, request)
        except IdempotencyConflict:
            raise
        except (StorageError, sqlite3.DatabaseError, OSError):
            self._lifecycle.health.storage_fault("MEMORY_STORAGE_FAILED")
            raise
        return status, _json({"contract_version": CAPABILITY, "instance_id": self.session.instance_id} | result)

    def _apply_candidate(self, candidates: MemoryCandidateService, operation: str, scope: MemoryScope,
                         request: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        assert self._versions is not None
        if operation == "candidate-list":
            return 200, {"candidates": [_candidate(item) for item in candidates.list_pending(scope=scope, **request)]}
        if operation == "candidate-origin":
            origin = candidates.origin_for(scope=scope, **request)
            return 200, {"origin": None if origin is None else asdict(origin)}
        if operation == "candidate-propose":
            proposed_paths = tuple(request.pop("source_paths"))
            candidates.terminal_for(scope=scope, run_id=request["run_id"])
            observed = self._versions.capture(scope.id, proposed_paths)
            item = candidates.propose_from_run(scope=scope, workspace_sha256=observed.sha256, version=observed, **request)
            return 200, {"candidate": _candidate(item)}
        version = None
        if request["action"] in SAVING_ACTIONS:
            paths = candidates.pending_paths(scope=scope, candidate_id=request["candidate_id"])
            if paths == ():
                raise MemoryConflict("The candidate has no verified file selection")
            if paths is not None:
                version = self._versions.capture(scope.id, paths)
        record = candidates.review(scope=scope, version=version, **request)
        return 200, {"record": None if record is None else _record(record)}

    @staticmethod
    def _apply(service: MemoryService, operation: str, scope: MemoryScope,
               request: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if operation == "get":
            return 200, {"record": _record(service.get(scope=scope, **request))}
        if operation == "list":
            return 200, {"records": [_record(record) for record in service.list(scope=scope, **request)]}
        if operation == "search":
            return 200, {"records": [_record(record) for record in service.search(scope=scope, **request)]}
        if operation == "save":
            return 201, {"record": _record(service.save(scope=scope, **request))}
        if operation == "revise":
            return 200, {"record": _record(service.revise(scope=scope, **request))}
        if operation == "revoke":
            service.revoke(scope=scope, **request)
        elif operation == "forget":
            service.forget(scope=scope, **request)
        else:
            service.set_recall_enabled(scope=scope, **request)
        return 200, {}
