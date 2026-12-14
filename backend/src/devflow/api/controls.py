"""Authenticated frozen same-Run controls, separate from creation and recovery."""

from __future__ import annotations

import re
import sqlite3
from typing import TYPE_CHECKING, Any, Protocol
from uuid import uuid4

from contracts.api import validate_http_request, validate_http_response
from contracts.logical_observation_v2 import validate_control_response
from contracts.validation import ContractError, loads
from devflow.api.desktop import DesktopProtocolError, DesktopSession
from devflow.infrastructure.sqlite.database import _canonical_json
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import ArtifactError
from devflow.application.common.errors import IdempotencyConflict, StorageError

if TYPE_CHECKING:
    from devflow.runtime.execution_owner import AgentExecutionOwner
    from devflow.runtime.execution_shutdown import ExecutionShutdown


CAPABILITY = "run.control"
MAX_REQUEST_BYTES = 16384
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_RESOURCE = r"([A-Za-z0-9][A-Za-z0-9_-]{0,127})"
_ROUTES = (
    (re.compile(r"/api/v2/runs/" + _RESOURCE + r"/pause\Z"), "pauseRun"),
    (re.compile(r"/api/v2/runs/" + _RESOURCE + r"/continue\Z"), "continueRun"),
    (re.compile(r"/api/v2/runs/" + _RESOURCE + r"/inputs\Z"), "submitGuidance"),
    (re.compile(r"/api/v2/runs/" + _RESOURCE + r"/cancel\Z"), "cancelRun"),
    (re.compile(r"/api/v2/questions/" + _RESOURCE + r"/answer\Z"), "answerQuestion"),
    (re.compile(r"/api/v2/approvals/" + _RESOURCE + r"/decision\Z"), "decideApproval"),
)
_UNSUPPORTED = re.compile(r"/api/v2/runs/" + _RESOURCE + r"/(?:retry|recover)\Z")
_COUNTERS = frozenset({"expected_pause_generation", "expected_run_version", "question_revision",
                       "expected_question_version", "approval_revision", "expected_approval_version"})
_ERRORS = {
    "INVALID_REQUEST": 422, "AUTHENTICATION_REQUIRED": 401, "ORIGIN_FORBIDDEN": 403,
    "NOT_FOUND": 404, "METHOD_NOT_ALLOWED": 405, "PAYLOAD_TOO_LARGE": 413,
    "REQUEST_TIMEOUT": 408, "UNSUPPORTED_MEDIA_TYPE": 415, "HEADERS_TOO_LARGE": 431,
    "SERVICE_UNAVAILABLE": 503, "INTERNAL_ERROR": 500, "IDEMPOTENCY_CONFLICT": 409,
    "RUN_NOT_FOUND": 404, "QUESTION_NOT_FOUND": 404, "APPROVAL_NOT_FOUND": 404,
    "RUN_TERMINAL_OR_MISSING": 409, "RUN_STOPPING": 409, "RUN_NOT_ACCEPTING_INPUT": 409,
    "RUN_VERSION_CONFLICT": 409, "PAUSE_GENERATION_CONFLICT": 409,
    "QUESTION_NOT_PENDING": 409, "QUESTION_VERSION_CONFLICT": 409, "QUESTION_EXPIRED": 409,
    "APPROVAL_NOT_PENDING": 409, "APPROVAL_VERSION_CONFLICT": 409, "APPROVAL_EXPIRED": 409,
    "CONTEXT_SUPERSEDED": 409, "POLICY_CHANGED": 409, "WAIT_BINDING_CONFLICT": 409,
    "WAIT_RUN_STATE_CONFLICT": 409, "RUN_WAIT_SLOT_CONFLICT": 409,
    "RUN_NATIVE_CONFIRMATION_REQUIRED": 409, "RUN_AUTHORIZATION_REVOKED": 409,
    "RUN_AUTHORIZATION_OWNER_REQUIRED": 409, "RUN_AUTHORIZATION_OWNER_CHANGED": 409,
    "RUN_CONFIGURATION_UNAVAILABLE": 409, "EXECUTION_OWNER_REQUIRED": 409,
    "INPUT_TOO_LARGE": 413, "INPUT_BACKLOG_FULL": 429, "EXECUTION_CONTROL_CAPACITY": 429,
    "BACKEND_NOT_READY": 503, "ADMISSION_CLOSED": 503, "LIFECYCLE_INGRESS_CLOSED": 503,
}


class _ControlsService(Protocol):
    owner: AgentExecutionOwner
    shutdown: ExecutionShutdown

    async def execute(self, operation_id: str, resource_id: str, body: dict[str, Any], *,
                      idempotency_key: str) -> tuple[int, dict[str, Any]]: ...


def is_controls_path(path: str) -> bool:
    """Identify control-shaped paths; the server preserves GET inputs observation."""
    return any(pattern.fullmatch(path) is not None for pattern, _ in _ROUTES) or _UNSUPPORTED.fullmatch(path) is not None


def controls_error(error: Exception) -> tuple[int, bytes]:
    code = "INTERNAL_ERROR"
    if isinstance(error, IdempotencyConflict):
        code = "IDEMPOTENCY_CONFLICT"
    elif isinstance(error, (StorageError, sqlite3.DatabaseError, ArtifactError)):
        code = "SERVICE_UNAVAILABLE"
    elif isinstance(error, (DesktopProtocolError, AdmissionDenied)):
        code = error.code if error.code in _ERRORS else "SERVICE_UNAVAILABLE"
    elif isinstance(error, TimeoutError):
        code = "REQUEST_TIMEOUT"
    elif isinstance(error, (ContractError, ValueError)):
        code = "INVALID_REQUEST"
    status = _ERRORS[code]
    result = {"request_id": "request_" + uuid4().hex, "error": {
        "code": code, "message": code, "retryable": status in (409, 429, 503), "details": {}}}
    validate_http_response("cancelRun", status, result, version=2)
    return status, _canonical_json(result).encode("utf-8")


class DesktopControlsApi:
    def __init__(self, session: DesktopSession, service: _ControlsService) -> None:
        if (session._health is not service.owner.scheduler.health or service.shutdown.owner is not service.owner
                or not isinstance(session._runtime, DesktopLifecycle) or session._runtime._execution is not service.shutdown):
            raise ValueError("Controls require the original desktop connection and execution shutdown")
        self.session, self.service = session, service

    async def response(self, method: str, path: str, query: str, authorization: str | None,
                       body: bytes, last_event_id: str | None, idempotency_key: str | None,
                       hitl_version: str | None) -> tuple[int, bytes]:
        self.session.authenticate(authorization)
        if CAPABILITY not in self.session._capabilities:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        for pattern, operation in _ROUTES:
            match = pattern.fullmatch(path)
            if match is not None:
                break
        else:
            raise DesktopProtocolError("NOT_FOUND")
        if method != "POST":
            raise DesktopProtocolError("METHOD_NOT_ALLOWED")
        if query or last_event_id is not None or type(body) is not bytes:
            raise DesktopProtocolError("INVALID_REQUEST")
        if len(body) > MAX_REQUEST_BYTES:
            raise DesktopProtocolError("PAYLOAD_TOO_LARGE")
        try:
            document = loads(body.decode("utf-8", errors="strict"))
            headers = {"Idempotency-Key": idempotency_key, "X-DevFlow-HITL-Version": hitl_version}
            validate_http_request(operation, document, headers=headers, path_params={"id": match[1]}, version=2)
            if any(type(document[key]) is not int for key in _COUNTERS & document.keys()):
                raise ContractError("Invalid control counter")
        except (ContractError, UnicodeError, ValueError, RecursionError):
            raise DesktopProtocolError("INVALID_REQUEST") from None
        assert isinstance(idempotency_key, str)
        # Original receipt lookup and emergency stop precede mutable admission
        # in the owning service; a readiness read here would reorder that work.
        status, result = await self.service.execute(operation, match[1], document, idempotency_key=idempotency_key)
        try:
            validate_control_response(operation, status, result)
            encoded = _canonical_json(result).encode("utf-8")
            if len(encoded) > MAX_RESPONSE_BYTES:
                raise ContractError("Control response exceeds capacity")
        except (ContractError, UnicodeError, TypeError, ValueError, RecursionError):
            raise StorageError("CONTROL_RESPONSE_INVALID") from None
        return status, encoded
