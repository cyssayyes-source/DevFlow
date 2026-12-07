"""Dedicated native-only generation routes; secret bodies are never commands."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Any

from contracts.desktop_generation_v1 import generation_from_json, generation_to_json
from contracts.validation import ContractError
from devflow.api.desktop import DesktopProtocolError, DesktopSession
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.artifacts import ArtifactError
from devflow.runtime.ports.credentials import SecretValue
from devflow.runtime.ports.storage import IdempotencyConflict, StorageError
from devflow.runtime.runs import RunCreationError

if TYPE_CHECKING:
    from devflow.runtime.generation import GenerationService


CAPABILITY = "desktop-generation.v1"
_PREFIX = "/desktop-generation/v1/"
_REQUESTS = {"prepare": "PrepareRequest", "confirm": "ConfirmRequest",
             "resolve": "ResolveRequest", "revoke": "RevokeRequest"}
_REFUSALS = frozenset({"GENERATION_INSTANCE_CHANGED", "GENERATION_ALREADY_RECEIVED", "GENERATION_OPERATION_PENDING",
    "RUN_CREATION_INTENT_MISMATCH", "RUN_CREATION_INTENT_NOT_FOUND", "RUN_CREATION_OWNER_CHANGED",
    "RUN_CREATION_INTENT_REVOKED", "RUN_CREATION_INTENT_EXPIRED", "RUN_CREATION_ALREADY_CONSUMED",
    "RUN_CREATION_CONFIRMATION_REUSED", "RUN_VERSION_CONFLICT", "RUN_VERSION_REQUIRED", "RUN_AUTHORIZATION_REVOKED"})


def is_generation_path(path: str) -> bool:
    return path == _PREFIX[:-1] or path.startswith(_PREFIX)


def generation_error(error: Exception) -> tuple[int, bytes]:
    code, status = "INTERNAL_ERROR", 500
    if isinstance(error, (RunCreationError, IdempotencyConflict)):
        code, status = "GENERATION_CONFLICT", 409
    elif isinstance(error, (StorageError, sqlite3.DatabaseError, ArtifactError)):
        code, status = "SERVICE_UNAVAILABLE", 503
    elif isinstance(error, (DesktopProtocolError, AdmissionDenied)):
        code = error.code
        if code in _REFUSALS:
            status = 409
        elif code == "AUTHENTICATION_REQUIRED":
            status = 401
        elif code in {"NOT_FOUND", "METHOD_NOT_ALLOWED", "INVALID_REQUEST"}:
            status = {"NOT_FOUND": 404, "METHOD_NOT_ALLOWED": 405, "INVALID_REQUEST": 422}[code]
        elif code in {"GENERATION_CAPACITY", "EXECUTION_CONTROL_CAPACITY"}:
            code, status = "GENERATION_CAPACITY", 429
        else:
            code, status = "SERVICE_UNAVAILABLE", 503
    elif isinstance(error, (ContractError, ValueError)):
        code, status = "INVALID_REQUEST", 422
    # These values are fixed above and never derived from exception text/body.
    return status, generation_to_json("Error", {"error_code": code})


class GenerationApi:
    def __init__(self, session: DesktopSession, service: GenerationService) -> None:
        if (session._instance_id != service.instance_id or session._health is not service.owner.scheduler.health
                or not isinstance(session._runtime, DesktopLifecycle)
                or session._runtime._execution is not service.shutdown):
            raise ValueError("Generation requires the original desktop connection and execution shutdown")
        self.session, self.service = session, service

    async def response(self, method: str, path: str, query: str, authorization: str | None,
                       body: bytes, last_event_id: str | None) -> tuple[int, bytes]:
        self.session.authenticate(authorization)
        if CAPABILITY not in self.session._capabilities:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        operation = path.removeprefix(_PREFIX)
        if not path.startswith(_PREFIX) or operation not in _REQUESTS:
            raise DesktopProtocolError("NOT_FOUND")
        if method != "POST":
            raise DesktopProtocolError("METHOD_NOT_ALLOWED")
        if query or last_event_id is not None:
            raise DesktopProtocolError("INVALID_REQUEST")
        document: dict[str, Any] = generation_from_json(_REQUESTS[operation], body)
        body = b""
        if document["instance_id"] != self.session._instance_id:
            raise AdmissionDenied("GENERATION_INSTANCE_CHANGED")
        if operation in {"prepare", "confirm"}:
            readiness = self.session.readiness(authorization)
            if not readiness["admission_open"]:
                raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        if operation == "prepare":
            result = await self.service.prepare(document)
            return 200, generation_to_json("PreparedGeneration", result)
        if operation == "confirm":
            secret = SecretValue(document.pop("secret"))
            try:
                result = await self.service.confirm(document["intent"],
                    confirmation_id=document["confirmation_id"], secret=secret)
            finally:
                del secret
        elif operation == "revoke":
            result = await self.service.revoke(document["intent"],
                expected_run_version=document["expected_run_version"], idempotency_key=document["idempotency_key"])
        else:
            result = self.service.resolve(document["intent"])
        return 200, generation_to_json("GenerationStatus", result)
