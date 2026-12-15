"""Trusted main generation with retained work and secretless receipts."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import sqlite3
from typing import Any, TypeVar, cast

from contracts import desktop_generation_v1, desktop_generation_v2, desktop_generation_v3
from contracts.logical_run_v1 import CONTRACT_VERSION as LOGICAL_RUN_CONTRACT
from contracts.validation import loads
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import run_revocations
from devflow.infrastructure.sqlite.database import request_digest
from devflow.runtime.execution_owner import AgentExecutionOwner
from devflow.runtime.execution_shutdown import ExecutionShutdown
from devflow.runtime.models import ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.credentials import CredentialError, SecretValue
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.run_authorization_service import RunAuthorizationService
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.application.runs.snapshots import encode_snapshot as _encode, snapshot_hash as _hash
from devflow.application.common.errors import RunCreationError
from devflow.application.common.time import utc_timestamp


T = TypeVar("T")


@dataclass(slots=True)
class _Confirmation:
    confirmation_id: str
    running: bool = True
    execution: str = "not_started"
    error_code: str | None = None


async def _worker(call: Callable[[], T]) -> T:
    task = asyncio.create_task(asyncio.to_thread(call))
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


class GenerationService:
    """Only trusted composition may expose this to the original main send owner.

    instance_id is the current authenticated desktop connection, not the durable
    intent's BackendOwner instance. Resolve never acquires execution authority.
    """

    def __init__(self, owner: AgentExecutionOwner, intents: RunCreationIntentService,
                 shutdown: ExecutionShutdown, *, instance_id: str,
                 contract_version: str = "desktop-generation.v1") -> None:
        if contract_version not in {"desktop-generation.v1", desktop_generation_v2.CONTRACT_VERSION}:
            raise ValueError("Explicit supported generation protocol required")
        logical = contract_version == desktop_generation_v2.CONTRACT_VERSION
        expected = ModelProtocol.ATTEMPT_V1 if logical else ModelProtocol.GENERIC_V2
        if owner.models.protocol != expected:
            raise ValueError("Generation protocol must match the original execution owner")
        self._contract_version = contract_version
        self._codec = desktop_generation_v2 if logical else desktop_generation_v1
        intents._identifier(instance_id)
        owner._require_loop()
        if (owner._credential_store is None or owner._credential_store.intents is not intents
                or intents.runs is not owner.runs or intents.owner is not owner.scheduler.owner
                or shutdown.owner is not owner):
            raise ValueError("Generation requires the original execution, intent and credential owners")
        self.owner, self.intents, self.shutdown = owner, intents, shutdown
        self.credentials = owner._credential_store
        self.instance_id = instance_id
        self.authorization = RunAuthorizationService(intents, shutdown.cancellation)
        self._confirmations: dict[str, _Confirmation] = {}
        self._busy: set[str] = set()
        self._observation = 0

    @property
    def contract_version(self) -> str:
        return self._contract_version

    def _fault(self) -> None:
        if self.owner.scheduler.health.snapshot().status != "storage_fault":
            self.owner.scheduler.health.storage_fault("GENERATION_STORAGE_UNAVAILABLE")

    def _reference(self, reference: dict[str, Any]) -> dict[str, Any]:
        return cast(dict[str, Any], self._codec.generation_from_json(
            "IntentReference", self._codec.generation_to_json("IntentReference", reference)))

    def _load(self, reader: SqliteUnitOfWork | sqlite3.Connection,
              reference: dict[str, Any]) -> tuple[sqlite3.Row, dict[str, Any]]:
        row, document = self.intents.load_verified(reader, reference["intent_id"], digest=reference["sha256"],
            confirmation_scope=reference["confirmation_scope"])
        if row["instance_id"] != reference["instance_id"]:
            raise AdmissionDenied("RUN_CREATION_INTENT_MISMATCH")
        logical = document["request"].get("contract_version") == LOGICAL_RUN_CONTRACT
        if logical != (self._contract_version == desktop_generation_v2.CONTRACT_VERSION):
            raise AdmissionDenied("GENERATION_PROTOCOL_MISMATCH")
        return row, document

    @staticmethod
    def _receipt_request(reference: dict[str, Any], confirmation_id: str) -> dict[str, Any]:
        return {"intent": reference, "confirmation_id": confirmation_id}

    def _received(self, reader: SqliteUnitOfWork | sqlite3.Connection,
                  reference: dict[str, Any]) -> dict[str, Any] | None:
        receipt = reader.execute("SELECT * FROM command_receipts WHERE scope=? AND idempotency_key='receive'",
            ("generation_confirm:" + reference["intent_id"],)).fetchone()
        if receipt is None:
            return None
        try:
            value = loads(receipt["response_body"])
            if (type(value) is not dict or set(value) != {"version", "intent", "confirmation_id", "instance_id"}
                    or value["version"] != "devflow.generation-received.v1"
                    or _encode(value["intent"]) != _encode(reference)
                    or _encode(value) != receipt["response_body"] or receipt["response_status"] != 202):
                raise ValueError("Original confirmation receipt differs")
            self.intents._identifier(value["confirmation_id"])
            self.intents._identifier(value["instance_id"])
            if receipt["request_hash"] != request_digest(self._receipt_request(reference, value["confirmation_id"])):
                raise ValueError("Original confirmation request differs")
            return value
        except (ValueError, TypeError, KeyError, RunCreationError) as error:
            raise StorageError("GENERATION_RECEIPT_CORRUPT") from error

    def _accept(self, reference: dict[str, Any], confirmation_id: str) -> None:
        with self.intents.database.transaction() as tx:
            row, _ = self._load(tx, reference)
            self.intents._original(tx, row)
            if self._received(tx, reference) is not None:
                raise AdmissionDenied("GENERATION_ALREADY_RECEIVED")
            self.intents._unused(row)
            tx.store_receipt("generation_confirm:" + row["id"], "receive",
                self._receipt_request(reference, confirmation_id), 202,
                {"version": "devflow.generation-received.v1", "intent": reference,
                 "confirmation_id": confirmation_id, "instance_id": self.instance_id},
                utc_timestamp(self.intents.now()))
            tx.commit()

    async def prepare(self, request: dict[str, Any], *, automatic_history: bool = False) -> dict[str, Any]:
        if automatic_history and self._contract_version != desktop_generation_v2.CONTRACT_VERSION:
            raise AdmissionDenied("GENERATION_PROTOCOL_MISMATCH")
        codec = desktop_generation_v3 if automatic_history else self._codec
        request = codec.generation_from_json("PrepareRequest", codec.generation_to_json("PrepareRequest", request))
        if request["instance_id"] != self.instance_id:
            raise AdmissionDenied("GENERATION_INSTANCE_CHANGED")
        wire_request = request["request"]
        # Normalize to the persisted representation so an exact retry can recover a pre-upgrade intent.
        original_request = wire_request | {"contract_version": LOGICAL_RUN_CONTRACT} if automatic_history else wire_request

        async def perform() -> dict[str, Any]:
            intent = await _worker(lambda: self.intents.prepare(request["session_id"], original_request,
                idempotency_key=request["idempotency_key"], confirmation_scope=request["confirmation_scope"]))
            document = intent.document()
            configuration = document["configuration"]
            profile = configuration["runtime_profile"]
            reference = {"instance_id": document["instance_id"], "intent_id": intent.id,
                         "sha256": intent.sha256, "confirmation_scope": document["confirmation_scope"]}
            result = {"instance_id": self.instance_id, "intent": reference,
                "created_at": document["created_at"], "expires_at": document["expires_at"],
                "session_id": document["session_id"], "idempotency_key": document["idempotency_key"],
                "request": wire_request if automatic_history else document["request"],
                **{key: configuration[key] for key in ("workspace_id", "canonical_root", "root_identity",
                    "capabilities", "permission_preset", "execution_mode")},
                "provider_binding": profile["provider_binding"], "model_profile": profile["model_binding"]["profile"],
                "thinking": profile["model_binding"]["thinking"], "streaming": profile["streaming"],
                "profile_id": profile["profile_id"], "profile_version": profile["profile_version"],
                "tool_catalog": profile["tool_catalog"], "profile_sha256": _hash(_encode(profile)),
                "sources": [{key: source[key] for key in ("id", "version", "content_hash")}
                            for source in document["sources"]], "status": self.resolve(reference)}
            if self._contract_version == desktop_generation_v2.CONTRACT_VERSION:
                result["contract_version"] = request["contract_version"]
            codec.generation_to_json("PreparedGeneration", result)
            return result

        return await asyncio.shield(self.owner.spawn_control(perform))

    async def confirm(self, reference: dict[str, Any], *, confirmation_id: str,
                      secret: SecretValue) -> dict[str, Any]:
        self.owner._require_loop()
        reference = self._reference(reference)
        self.intents._identifier(confirmation_id)
        if type(secret) is not SecretValue or len(secret.reveal()) > 4096:
            raise AdmissionDenied("RUN_CREDENTIAL_VALUE_INVALID")
        intent_id = reference["intent_id"]
        if intent_id in self._busy:
            raise AdmissionDenied("GENERATION_OPERATION_PENDING")
        if intent_id in self._confirmations:
            raise AdmissionDenied("GENERATION_ALREADY_RECEIVED")
        record = _Confirmation(confirmation_id)
        accepted = False

        async def perform() -> dict[str, Any]:
            nonlocal secret, accepted
            try:
                self._accept(reference, confirmation_id)
                accepted = True
                if len(self._confirmations) >= 64:
                    # Completed observations may expire; durable receive receipts never do.
                    oldest = next(key for key, value in self._confirmations.items() if not value.running)
                    del self._confirmations[oldest]
                self._confirmations[intent_id] = record
                run = await _worker(lambda: self.intents.confirm(intent_id, digest=reference["sha256"],
                    confirmation_scope=reference["confirmation_scope"], confirmation_id=confirmation_id))
                self.credentials.install(intent_id, digest=reference["sha256"],
                    confirmation_scope=reference["confirmation_scope"], confirmation_id=confirmation_id, secret=secret)
                record.execution = "starting"
                self.owner.start_confirmed(run["id"])
                record.execution = "started"
            except asyncio.CancelledError:
                record.error_code = "GENERATION_OPERATION_INTERRUPTED"
                raise
            except (AdmissionDenied, RunCreationError, IdempotencyConflict, CredentialError) as error:
                if not accepted:
                    raise
                record.error_code = self._failure_code(error)
                if record.execution == "starting":
                    record.execution = "failed"
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                record.error_code = "GENERATION_STORAGE_UNAVAILABLE"
                self._fault()
                raise
            except Exception:
                record.error_code = "GENERATION_OPERATION_FAILED"
                if record.execution == "starting":
                    record.execution = "failed"
            finally:
                secret = None  # type: ignore[assignment]
                record.running = False
                self._busy.discard(intent_id)
            return self.resolve(reference)

        task = self.owner.spawn_control(perform)
        self._busy.add(intent_id)
        return await asyncio.shield(task)

    @staticmethod
    def _failure_code(error: Exception) -> str:
        # Expose categories only, never provider/body/path text from exceptions.
        if isinstance(error, IdempotencyConflict):
            return "GENERATION_CONFLICT"
        if isinstance(error, CredentialError):
            return "GENERATION_CREDENTIAL_UNAVAILABLE"
        if isinstance(error, RunCreationError):
            return "GENERATION_CREATION_REFUSED"
        return "GENERATION_ADMISSION_REFUSED"

    def resolve(self, reference: dict[str, Any]) -> dict[str, Any]:
        """Ordered local observations; not an atomic cross-store snapshot or restart command."""
        self.owner._require_loop()
        reference = self._reference(reference)
        try:
            with self.intents.runs.operation(), self.intents.database.snapshot() as reader:
                row, document = self._load(reader, reference)
                run = self.intents.verified_receipt(reader, row, document) if row["status"] == "consumed" else None
                received = self._received(reader, reference)
                if run is not None and received is not None and row["confirmation_id"] != received["confirmation_id"]:
                    raise StorageError("GENERATION_RECEIPT_CORRUPT")
                revocation = run_revocations.original(reader, row["id"])
            record = self._confirmations.get(reference["intent_id"])
            if record is not None and received is not None and record.confirmation_id != received["confirmation_id"]:
                raise StorageError("GENERATION_RECEIPT_CORRUPT")
            self._observation += 1
            now = self.intents.now()
            health = self.owner.scheduler.health.snapshot()
            result = {"instance_id": self.instance_id, "intent": reference, "state": row["status"],
                "expired": now >= datetime.fromisoformat(row["expires_at"]),
                "confirmable": (row["status"] == "prepared" and received is None and record is None
                    and reference["intent_id"] not in self._busy and not self.owner._closed
                    and health.status == "healthy" and not health.maintenance_reasons
                    and (row["worker_id"], row["instance_id"]) == (self.intents.owner.worker_id, self.intents.owner.instance_id)
                    and datetime.fromisoformat(row["created_at"]) <= now < datetime.fromisoformat(row["expires_at"])),
                "run": run, "credential_state": "absent" if run is None else self.credentials.state(run["id"]),
                "authorization": "revoked" if revocation is not None or row["status"] == "revoked" else
                    "active" if run is not None else "unconsumed",
                "confirmation_id": received["confirmation_id"] if received is not None else row["confirmation_id"],
                "operation_pending": reference["intent_id"] in self._busy,
                "worker_state": ("running" if record.running else "finished") if record is not None else
                    "unavailable" if received is not None or run is not None else "not_received",
                "execution": record.execution if record is not None else "unavailable" if run is not None else "not_started",
                "error_code": record.error_code if record is not None else None,
                "observation_id": self._observation}
            self._codec.validate_generation("GenerationStatus", result)
            return result
        except (RunCreationError, IdempotencyConflict):
            raise
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self._fault()
            raise

    async def revoke(self, reference: dict[str, Any], *, expected_run_version: int | None,
                     idempotency_key: str) -> dict[str, Any]:
        self.owner._require_loop()
        reference = self._reference(reference)
        self._codec.validate_generation("RevokeRequest", {"instance_id": self.instance_id, "intent": reference,
            "expected_run_version": expected_run_version, "idempotency_key": idempotency_key})
        intent_id = reference["intent_id"]
        if intent_id in self._busy:
            raise AdmissionDenied("GENERATION_OPERATION_PENDING")

        async def perform() -> dict[str, Any]:
            try:
                status = self.resolve(reference)
                if status["state"] == "consumed":
                    if expected_run_version is None:
                        raise AdmissionDenied("RUN_VERSION_REQUIRED")
                    # This path signals original asyncio owners; keep it on their loop.
                    self.authorization.revoke(intent_id, digest=reference["sha256"],
                        confirmation_scope=reference["confirmation_scope"], expected_run_version=expected_run_version,
                        idempotency_key=idempotency_key)
                else:
                    if expected_run_version is not None:
                        raise AdmissionDenied("RUN_VERSION_CONFLICT")
                    self.intents.revoke(intent_id, digest=reference["sha256"],
                        confirmation_scope=reference["confirmation_scope"])
            finally:
                self._busy.discard(intent_id)
            return self.resolve(reference)

        task = self.owner.spawn_control(perform)
        self._busy.add(intent_id)
        return await asyncio.shield(task)
