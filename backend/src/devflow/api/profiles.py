"""Authenticated nonsecret desktop model registration and receipt queries."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
import json
import sqlite3
from typing import TYPE_CHECKING, Any

from contracts import desktop_profiles_v1, desktop_profiles_v2, desktop_profiles_v3, desktop_profiles_v4
from contracts.desktop_profiles_v1 import MAX_RESPONSE_BYTES, profiles_to_json
from contracts.validation import ContractError
from devflow.api.desktop import DesktopProtocolError, DesktopSession
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.models import ModelProtocol
from devflow.runtime.native_agent_catalog import InstalledAgentCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import ArtifactError
from devflow.application.common.errors import IdempotencyConflict, StorageError

if TYPE_CHECKING:
    from devflow.runtime.desktop_profiles import DesktopProfileRecord, DesktopProfileRegistry, ProfileMutationReceipt
    from devflow.runtime.run_creation_intents import RunCreationIntentService
    from devflow.runtime.execution_owner import AgentExecutionOwner


CAPABILITY = "desktop-profiles.v1"
LOGICAL_CAPABILITY = "desktop-profiles.v2"
AGENT_CAPABILITY = "desktop-profiles.v3"
COMPACTION_CAPABILITY = "desktop-profiles.v4"
_PREFIXES = {CAPABILITY: "/desktop-profiles/v1/", LOGICAL_CAPABILITY: "/desktop-profiles/v2/",
             AGENT_CAPABILITY: "/desktop-profiles/v3/", COMPACTION_CAPABILITY: "/desktop-profiles/v4/"}
_REQUESTS = {"register": "RegisterRequest", "resolve-register": "RegisterRequest",
    "revoke": "RevokeRequest", "resolve-revoke": "RevokeRequest", "get": "GetRequest",
    "list": "ListRequest", "history": "HistoryRequest"}
_CONFLICTS = frozenset({"DESKTOP_PROFILE_VERSION_CONFLICT", "DESKTOP_PROFILE_REVOKED",
    "DESKTOP_PROFILE_NOT_MANAGED", "DESKTOP_PROFILE_IN_USE", "DESKTOP_PROFILE_PRESET_CHANGED",
    "DESKTOP_PROFILE_INSTANCE_CHANGED", "DESKTOP_PROFILE_PROTOCOL_MISMATCH"})


def is_profiles_path(path: str) -> bool:
    return any(path == prefix[:-1] or path.startswith(prefix) for prefix in _PREFIXES.values())


def profiles_error(error: Exception) -> tuple[int, bytes]:
    code, status = "INTERNAL_ERROR", 500
    if isinstance(error, IdempotencyConflict):
        code, status = "DESKTOP_PROFILE_REQUEST_CONFLICT", 409
    elif isinstance(error, (StorageError, sqlite3.DatabaseError, ArtifactError, OSError)):
        code, status = "SERVICE_UNAVAILABLE", 503
    elif isinstance(error, (DesktopProtocolError, AdmissionDenied)):
        code = error.code
        if code in _CONFLICTS:
            status = 409
        elif code == "DESKTOP_PROFILE_LIMIT":
            status = 429
        elif code in {"AUTHENTICATION_REQUIRED", "NOT_FOUND", "METHOD_NOT_ALLOWED", "INVALID_REQUEST"}:
            status = {"AUTHENTICATION_REQUIRED": 401, "NOT_FOUND": 404,
                      "METHOD_NOT_ALLOWED": 405, "INVALID_REQUEST": 422}[code]
        else:
            code, status = "SERVICE_UNAVAILABLE", 503
    elif isinstance(error, (ContractError, ValueError, TypeError)):
        code, status = "INVALID_REQUEST", 422
    return status, profiles_to_json("Error", {"error_code": code})


class DesktopProfilesApi:
    def __init__(self, session: DesktopSession, registry: DesktopProfileRegistry, *,
                 intents: RunCreationIntentService | None = None, owner: AgentExecutionOwner | None = None,
                 contract_version: str = CAPABILITY) -> None:
        if (contract_version not in _PREFIXES
                or registry.logical != (contract_version != CAPABILITY)
                or isinstance(registry.catalog, InstalledAgentCatalog) != (contract_version in {AGENT_CAPABILITY, COMPACTION_CAPABILITY})
                or registry.compaction != (contract_version == COMPACTION_CAPABILITY)):
            raise ValueError("The explicit profile protocol must match the original registry mode")
        if (not isinstance(session._runtime, DesktopLifecycle)
                or session._runtime.database is not registry.database or session._health is not registry.health
                or session._runtime.lease is not registry.lease):
            raise ValueError("Profiles require the original desktop data domain")
        if (intents is None) != (owner is None) or (intents is not None and (
                intents.database is not registry.database or intents._profile_loader != registry.snapshot
                or owner is None or owner.runs is not intents.runs or owner.scheduler.owner is not intents.owner)):
            raise ValueError("Dynamic selection requires the original registry loader")
        if owner is not None and owner.models.protocol != (
                ModelProtocol.ATTEMPT_V1 if registry.logical else ModelProtocol.GENERIC_V2):
            raise ValueError("Profile selection must match the original execution owner protocol")
        self.session, self.registry = session, registry
        self._owner = owner
        self._capability = contract_version
        self._prefix = _PREFIXES[contract_version]
        self._codec = (desktop_profiles_v4 if contract_version == COMPACTION_CAPABILITY else
                       desktop_profiles_v3 if contract_version == AGENT_CAPABILITY else
                       desktop_profiles_v2 if registry.logical else desktop_profiles_v1)
        self.selection_mode = "registered_only" if intents is None else "current_on_prepare"

    def _record(self, record: DesktopProfileRecord | None) -> dict[str, Any] | None:
        if record is None:
            return None
        try:
            value = record.profile.document()
            logical = value["version"] in {2, 3}
            if value["version"] == 3 and self._capability != COMPACTION_CAPABILITY:
                raise AdmissionDenied("DESKTOP_PROFILE_PROTOCOL_MISMATCH")
            if logical and self._capability == CAPABILITY:
                raise AdmissionDenied("DESKTOP_PROFILE_PROTOCOL_MISMATCH")
            if (logical and self._capability == LOGICAL_CAPABILITY
                    and value["model_binding"]["profile"]["capability_version"] == "desktop-agent-logical-v1"):
                raise AdmissionDenied("DESKTOP_PROFILE_PROTOCOL_MISMATCH")
            policy = ({"policy_id": value["model_binding"]["profile"]["capability_version"], "version": 1}
                      if logical else value["loop_policy"]["value"])
            result = {"proposal": asdict(record.proposal), "provider_binding": value["provider_binding"],
                "model_profile": value["model_binding"]["profile"],
                **{key: value[key] for key in ("profile_id", "profile_version", "tool_catalog", "capabilities")},
                "profile_sha256": record.profile.sha256,
                "policy": {"policy_id": policy["policy_id"], "version": policy["version"],
                    **{key: value[key] for key in ("max_output_tokens", "timeout_seconds", "max_tool_calls")}},
                "created_at": record.created_at, "status": record.status, "revoked_at": record.revoked_at}
            if self._capability != CAPABILITY:
                result["limits_mode"] = "loop_only.v1" if logical else "budget.v1"
            if value["version"] == 3:
                result.update({key: value[key] for key in ("compaction_policy", "compaction_instruction")})
            self._codec.profiles_to_json("ProfileRecord", result)
            return result
        except (ContractError, ValueError, TypeError, KeyError, AdmissionDenied) as error:
            if isinstance(error, AdmissionDenied) and error.code == "DESKTOP_PROFILE_PROTOCOL_MISMATCH":
                raise
            raise StorageError("DESKTOP_PROFILE_RECORD_CORRUPT") from error

    def _mutation(self, receipt: ProfileMutationReceipt | None) -> dict[str, Any]:
        record = None if receipt is None else self.registry.get(receipt.config_id, version=receipt.config_version)
        if receipt is not None and record is None:
            raise StorageError("DESKTOP_PROFILE_RECEIPT_CORRUPT")
        return {"receipt": None if receipt is None else asdict(receipt), "record": self._record(record)}

    def _page(self, records: tuple[DesktopProfileRecord, ...], request: dict[str, Any],
              common: dict[str, Any], *, history: bool) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        cursor_name = "next_after_version" if history else "next_after"
        result: dict[str, Any] = {"items": items, cursor_name: None}
        if history:
            result["config_id"] = request["config_id"]
        for index, record in enumerate(records):
            item = self._record(record)
            assert item is not None
            cursor = item["profile_version"] if history else record.proposal.config_id
            if index == len(records) - 1 and len(records) < request["limit"]:
                cursor = None
            candidate = common | result | {"items": [*items, item], cursor_name: cursor}
            # Count the exact canonical wire envelope without repeatedly running
            # schema validation over the growing page. Final encoding validates it.
            size = len(json.dumps(candidate, ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":"), allow_nan=False).encode("utf-8"))
            if size > MAX_RESPONSE_BYTES:
                if not items:
                    raise StorageError("DESKTOP_PROFILE_RECORD_TOO_LARGE")
                break
            items.append(item)
            result[cursor_name] = cursor
        return result

    def _dispatch(self, operation: str, request: dict[str, Any]) -> tuple[int, bytes]:
        from devflow.runtime.desktop_profiles import DesktopProfileProposal

        common = {"instance_id": self.session._instance_id, "selection_mode": self.selection_mode}
        if self._capability != CAPABILITY:
            common |= {"contract_version": self._capability, "registration_mode": "loop_only.v1"}
        with self.registry._source(), self.registry.health.lifecycle.operation():
            if operation in {"register", "resolve-register"}:
                proposal = DesktopProfileProposal(**request["proposal"])
                register = self.registry.register if operation == "register" else self.registry.resolve_register
                result = self._mutation(register(proposal, idempotency_key=request["idempotency_key"]))
                kind = "MutationResult"
            elif operation in {"revoke", "resolve-revoke"}:
                revoke = self.registry.revoke if operation == "revoke" else self.registry.resolve_revoke
                result = self._mutation(revoke(request["config_id"], expected_version=request["expected_version"],
                    idempotency_key=request["idempotency_key"]))
                kind = "MutationResult"
            elif operation == "get":
                result = {"record": self._record(self.registry.get(request["config_id"], version=request["version"]))}
                kind = "RecordResult"
            elif operation == "list":
                records = self.registry.list_current(after=request["after"], limit=request["limit"])
                result = self._page(records, request, common, history=False)
                kind = "ProfilePage"
            else:
                records = self.registry.history(request["config_id"], after_version=request["after_version"],
                    limit=request["limit"])
                result = self._page(records, request, common, history=True)
                kind = "ProfileHistory"
            return 200, self._codec.profiles_to_json(kind, common | result)

    async def response(self, method: str, path: str, query: str, authorization: str | None,
                       body: bytes, last_event_id: str | None) -> tuple[int, bytes]:
        self.session.authenticate(authorization)
        if self._capability not in self.session._capabilities:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        operation = path.removeprefix(self._prefix)
        if not path.startswith(self._prefix) or operation not in _REQUESTS:
            raise DesktopProtocolError("NOT_FOUND")
        if method != "POST":
            raise DesktopProtocolError("METHOD_NOT_ALLOWED")
        if query or last_event_id is not None:
            raise DesktopProtocolError("INVALID_REQUEST")
        request: dict[str, Any] = self._codec.profiles_from_json(_REQUESTS[operation], body)
        if request["instance_id"] != self.session._instance_id:
            raise AdmissionDenied("DESKTOP_PROFILE_INSTANCE_CHANGED")
        if operation in {"register", "revoke"} and not self.session.readiness(authorization)["admission_open"]:
            raise DesktopProtocolError("SERVICE_UNAVAILABLE")
        if self._owner is not None:
            return await asyncio.shield(self._owner.spawn_control(lambda: self._run_worker(operation, request)))
        return await self._run_worker(operation, request)

    async def _run_worker(self, operation: str, request: dict[str, Any]) -> tuple[int, bytes]:
        # Cancellation cannot abandon a queued worker that can still commit.
        with self.registry.health.lifecycle.operation():
            worker = asyncio.create_task(asyncio.to_thread(self._dispatch, operation, request))
            cancelled = False
            while not worker.done():
                try:
                    await asyncio.shield(worker)
                except asyncio.CancelledError:
                    cancelled = True
            result = worker.result()
            if cancelled:
                raise asyncio.CancelledError
            return result
