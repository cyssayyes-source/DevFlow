"""Dedicated main-only generation routes; secret bodies are never commands."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Any

from contracts import desktop_generation_v1, desktop_generation_v2, desktop_generation_v3
from contracts.desktop_generation_v1 import generation_to_json
from contracts.validation import ContractError
from devflow.api.desktop import DesktopProtocolError, DesktopSession
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import ArtifactError
from devflow.application.common.credentials import SecretValue
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.application.common.errors import RunCreationError

if TYPE_CHECKING:
    from devflow.runtime.generation import GenerationService


CAPABILITY = "desktop-generation.v1"
LOGICAL_CAPABILITY = "desktop-generation.v2"
AUTOMATIC_HISTORY_CAPABILITY = desktop_generation_v3.CONTRACT_VERSION
_AUTOMATIC_PREPARE = "/desktop-generation/v3/prepare"
_PREFIXES = {CAPABILITY: "/desktop-generation/v1/", LOGICAL_CAPABILITY: "/desktop-generation/v2/"}
_REQUESTS = {"prepare": "PrepareRequest", "confirm": "ConfirmRequest",
             "resolve": "ResolveRequest", "revoke": "RevokeRequest"}
_REFUSALS = frozenset({"GENERATION_INSTANCE_CHANGED", "GENERATION_ALREADY_RECEIVED", "GENERATION_OPERATION_PENDING",
    "RUN_CREATION_INTENT_MISMATCH", "RUN_CREATION_INTENT_NOT_FOUND", "RUN_CREATION_OWNER_CHANGED",
    "RUN_CREATION_INTENT_REVOKED", "RUN_CREATION_INTENT_EXPIRED", "RUN_CREATION_ALREADY_CONSUMED",
    "RUN_CREATION_CONFIRMATION_REUSED", "RUN_VERSION_CONFLICT", "RUN_VERSION_REQUIRED", "RUN_AUTHORIZATION_REVOKED",
    "GENERATION_PROTOCOL_MISMATCH"})


def is_generation_path(path: str) -> bool:
    return path == _AUTOMATIC_PREPARE or any(
        path == prefix[:-1] or path.startswith(prefix) for prefix in _PREFIXES.values())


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
        self._capability = service.contract_version
        self._prefix = _PREFIXES[self._capability]
        self._codec = desktop_generation_v2 if self._capability == LOGICAL_CAPABILITY else desktop_generation_v1

    async def response(self, method: str, path: str, query: str, authorization: str | None,
                       body: bytes, last_event_id: str | None) -> tuple[int, bytes]:
        self.session.authenticate(authorization)
        automatic_history = path == _AUTOMATIC_PREPARE and self._capability == LOGICAL_CAPABILITY
        capability = AUTOMATIC_HISTORY_CAPABILITY if automatic_history else self._capability
        if capability not in self.session._capabilities:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        operation = "prepare" if automatic_history else path.removeprefix(self._prefix)
        if not automatic_history and (not path.startswith(self._prefix) or operation not in _REQUESTS):
            raise DesktopProtocolError("NOT_FOUND")
        if method != "POST":
            raise DesktopProtocolError("METHOD_NOT_ALLOWED")
        if query or last_event_id is not None:
            raise DesktopProtocolError("INVALID_REQUEST")
        codec = desktop_generation_v3 if automatic_history else self._codec
        document: dict[str, Any] = codec.generation_from_json(_REQUESTS[operation], body)
        body = b""
        if document["instance_id"] != self.session._instance_id:
            raise AdmissionDenied("GENERATION_INSTANCE_CHANGED")
        if operation in {"prepare", "confirm"}:
            readiness = self.session.readiness(authorization)
            if not readiness["admission_open"]:
                raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        if operation == "prepare":
            result = await self.service.prepare(document, automatic_history=automatic_history)
            return 200, codec.generation_to_json("PreparedGeneration", result)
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
        return 200, self._codec.generation_to_json("GenerationStatus", result)
