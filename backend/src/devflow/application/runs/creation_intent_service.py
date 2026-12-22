"""Run creation intent application lifecycle and command orchestration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, ContextManager, Protocol
from uuid import uuid4

from contracts.validation import loads
from devflow.application.common.credentials import ProviderBinding
from devflow.application.common.errors import AdmissionDenied, IdempotencyConflict, StorageError
from devflow.application.common.time import utc_timestamp
from devflow.application.runs import history
from devflow.application.runs.create import PreparedRun, validate_creation
from devflow.application.runs.creation_intents import (
    CreationResolution,
    RunCreationIntent,
    require_intent_unused,
    validate_intent_identifier,
    validate_intent_lifetime,
    validate_intent_reference,
)
from devflow.application.runs.intent_documents import creation_document
from devflow.application.runs.intent_receipts import verify_creation_receipt
from devflow.application.runs.ports import RunRow
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.application.runs.snapshots import encode_snapshot, snapshot_hash


class IntentUnitOfWork(Protocol):
    @property
    def native_transaction(self) -> object: ...
    def load(self, intent_id: str) -> RunRow | None: ...
    def existing(self, session_id: str, key: str) -> RunRow | None: ...
    def has_receipt(self, scope: str, key: str) -> bool: ...
    def insert(self, document: dict[str, Any], encoded: str, digest: str) -> None: ...
    def receipt_facts(self, intent: RunRow) -> tuple[RunRow | None, RunRow | None, RunRow | None]: ...
    def confirmation_used(self, instance_id: str, scope: str, confirmation_id: str) -> bool: ...
    def consume(self, intent_id: str, run_id: str, confirmation_id: str, receipt_hash: str, consumed_at: str) -> None: ...
    def revoke(self, intent_id: str, revoked_at: str) -> None: ...
    def commit(self) -> None: ...


class IntentStore(Protocol):
    def transaction(self) -> ContextManager[IntentUnitOfWork]: ...
    def snapshot(self) -> ContextManager[IntentUnitOfWork]: ...


class CreationRunPort(Protocol):
    def operation(self) -> ContextManager[None]: ...
    def require_ready(self) -> None: ...
    def prepare_profiled(self, session_id: str, request: dict[str, Any], *, profile: FrozenRunProfile) -> PreparedRun: ...
    def recheck(self, transaction: object, session_id: str, config: dict[str, Any], binding: ProviderBinding) -> None: ...
    def selected_sources(
        self, transaction: object, session_id: str, request: dict[str, Any], *, context_selection: str | None = None,
    ) -> list[dict[str, Any]]: ...
    def stage_creation(
        self, transaction: object, session_id: str, request: dict[str, Any], *, idempotency_key: str,
        prepared: PreparedRun, creation_intent_id: str, expected_sources: str,
    ) -> dict[str, Any]: ...


class CreationOwnerPort(Protocol):
    worker_id: str
    instance_id: str
    backend_identity: dict[str, Any]
    storage_binding: dict[str, Any]

    def require_current(self, transaction: object) -> None: ...


@dataclass(frozen=True, slots=True)
class RunCreationIntentService:
    """No HTTP/UI authority is inferred from a profile or confirmation string."""

    runs: CreationRunPort
    profiles: TrustedRunProfiles
    owner: CreationOwnerPort
    store: IntentStore
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    profile_loader: Callable[[], TrustedRunProfiles] | None = None

    def now(self) -> datetime:
        value = self.clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("A timezone-aware trusted clock is required")
        return value.astimezone(timezone.utc)

    @staticmethod
    def _identifier(value: str) -> None:
        validate_intent_identifier(value)

    @staticmethod
    def _intent(row: RunRow) -> RunCreationIntent:
        return RunCreationIntent(row["id"], row["document_hash"], row["document"].encode("utf-8"))

    _document = staticmethod(creation_document)

    def load_verified(
        self, reader: IntentUnitOfWork, intent_id: str, *, digest: str, confirmation_scope: str,
    ) -> tuple[RunRow, dict[str, Any]]:
        validate_intent_reference(intent_id, digest, confirmation_scope)
        row = reader.load(intent_id)
        if row is None:
            raise AdmissionDenied("RUN_CREATION_INTENT_NOT_FOUND")
        document = self._document(row)
        if row["confirmation_scope"] != confirmation_scope or row["document_hash"] != digest:
            raise AdmissionDenied("RUN_CREATION_INTENT_MISMATCH")
        return row, document

    def _require_owner(self, tx: IntentUnitOfWork) -> None:
        try:
            self.owner.require_current(tx.native_transaction)
        except OSError as error:
            raise StorageError("RUN_CREATION_OWNER_STORAGE_UNAVAILABLE") from error

    def require_original(self, tx: IntentUnitOfWork, row: RunRow) -> None:
        self.runs.require_ready()
        self._require_owner(tx)
        if (row["worker_id"], row["instance_id"]) != (self.owner.worker_id, self.owner.instance_id):
            raise AdmissionDenied("RUN_CREATION_OWNER_CHANGED")

    def require_unused(self, row: RunRow) -> None:
        require_intent_unused(row["status"], row["created_at"], row["expires_at"], self.now())

    def prepare(
        self, session_id: str, request: dict[str, Any], *, idempotency_key: str,
        confirmation_scope: str, ttl_seconds: int = 300,
    ) -> RunCreationIntent:
        """Pin the exact original request, profile, root and ordered source facts."""
        validate_creation(session_id, request, idempotency_key)
        self._identifier(confirmation_scope)
        validate_intent_lifetime(ttl_seconds)
        request = loads(encode_snapshot(request))
        with self.runs.operation():
            with self.store.transaction() as tx:
                self.runs.require_ready()
                self._require_owner(tx)
                existing = self._existing(tx, session_id, idempotency_key, request, confirmation_scope)
                if existing is not None:
                    return existing
            profiles = self.profiles if self.profile_loader is None else self.profile_loader()
            if type(profiles) is not TrustedRunProfiles:
                raise AdmissionDenied("RUN_PROFILE_LOADER_INVALID")
            prepared = self.runs.prepare_profiled(session_id, request, profile=profiles.select(request["model"]))
            configuration = loads(prepared.configuration)
            with self.store.transaction() as tx:
                self.runs.require_ready()
                self._require_owner(tx)
                existing = self._existing(tx, session_id, idempotency_key, request, confirmation_scope)
                if existing is not None:
                    return existing
                self.runs.recheck(tx.native_transaction, session_id, configuration, prepared.binding)
                sources = self.runs.selected_sources(
                    tx.native_transaction, session_id, request, context_selection=configuration.get("context_selection"),
                )
                now = self.now()
                document = {
                    "version": "devflow.run-creation-intent.v1", "id": "creation_" + uuid4().hex,
                    "session_id": session_id, "idempotency_key": idempotency_key,
                    "worker_id": self.owner.worker_id, "instance_id": self.owner.instance_id,
                    "backend_identity": self.owner.backend_identity, "storage_binding": self.owner.storage_binding,
                    "confirmation_scope": confirmation_scope, "request": request,
                    "configuration": configuration, "sources": sources,
                    "created_at": utc_timestamp(now),
                    "expires_at": utc_timestamp(now + timedelta(seconds=ttl_seconds)),
                }
                encoded = encode_snapshot(document)
                digest = snapshot_hash(encoded)
                tx.insert(document, encoded, digest)
                self.runs.require_ready()
                tx.commit()
                return RunCreationIntent(document["id"], digest, encoded.encode("utf-8"))

    def _existing(
        self, tx: IntentUnitOfWork, session_id: str, key: str, request: dict[str, Any], scope: str,
    ) -> RunCreationIntent | None:
        row = tx.existing(session_id, key)
        if row is not None:
            document = self._document(row)
            if encode_snapshot(document["request"]) != encode_snapshot(request):
                raise IdempotencyConflict("Creation key is bound to the original intent request")
            if (row["confirmation_scope"], row["worker_id"], row["instance_id"]) != (
                scope, self.owner.worker_id, self.owner.instance_id,
            ):
                raise AdmissionDenied("RUN_CREATION_INTENT_MISMATCH")
            return self._intent(row)
        if tx.has_receipt("create_run:" + session_id, key):
            raise AdmissionDenied("RUN_CREATION_RECEIPT_CONFLICT")
        return None

    def confirm(
        self, intent_id: str, *, digest: str, confirmation_scope: str, confirmation_id: str,
    ) -> dict[str, Any]:
        """Authorize the exact original send after re-observing trusted inputs."""
        self._identifier(confirmation_id)
        with self.runs.operation():
            with self.store.transaction() as tx:
                row, document = self.load_verified(tx, intent_id, digest=digest, confirmation_scope=confirmation_scope)
                if row["status"] == "consumed":
                    return self.confirmed(tx, row, document, confirmation_id)
                self.require_original(tx, row)
                self.require_unused(row)
            profile = FrozenRunProfile(encode_snapshot(document["configuration"]["runtime_profile"]).encode("utf-8"))
            prepared = self.runs.prepare_profiled(document["session_id"], document["request"], profile=profile)
            configuration = loads(prepared.configuration)
            # A change in rollout mode must not reinterpret an already proposed send.
            configuration.pop("context_selection", None)
            frozen = document["configuration"].get("context_selection")
            if frozen in (history.ACTIVE_SELECTION, history.SHADOW_SELECTION):
                configuration["context_selection"] = frozen
            if encode_snapshot(configuration) != encode_snapshot(document["configuration"]):
                raise AdmissionDenied("RUN_CREATION_CONFIGURATION_CHANGED")
            configuration.update(creation_intent_id=intent_id, creation_intent_hash=digest)
            prepared = replace(prepared, configuration=encode_snapshot(configuration))
            with self.store.transaction() as tx:
                row, document = self.load_verified(tx, intent_id, digest=digest, confirmation_scope=confirmation_scope)
                if row["status"] == "consumed":
                    return self.confirmed(tx, row, document, confirmation_id)
                self.require_original(tx, row)
                self.require_unused(row)
                if tx.confirmation_used(row["instance_id"], confirmation_scope, confirmation_id):
                    raise AdmissionDenied("RUN_CREATION_CONFIRMATION_REUSED")
                result = self.runs.stage_creation(
                    tx.native_transaction, document["session_id"], document["request"],
                    idempotency_key=document["idempotency_key"], prepared=prepared,
                    creation_intent_id=intent_id, expected_sources=encode_snapshot(document["sources"]),
                )
                self.require_unused(row)
                tx.consume(
                    intent_id, result["id"], confirmation_id, snapshot_hash(encode_snapshot(result)),
                    utc_timestamp(self.now()),
                )
                self.runs.require_ready()
                tx.commit()
                return result

    def confirmed(
        self, reader: IntentUnitOfWork, row: RunRow, document: dict[str, Any], confirmation_id: str,
    ) -> dict[str, Any]:
        if row["confirmation_id"] != confirmation_id:
            raise AdmissionDenied("RUN_CREATION_CONFIRMATION_MISMATCH")
        return self.verified_receipt(reader, row, document)

    @staticmethod
    def verified_receipt(reader: IntentUnitOfWork, row: RunRow, document: dict[str, Any]) -> dict[str, Any]:
        return verify_creation_receipt(row, document, *reader.receipt_facts(row))

    def resolve(self, intent_id: str, *, digest: str, confirmation_scope: str) -> CreationResolution:
        """Read the original intent/receipt without refreshing or scheduling it."""
        with self.runs.operation():
            with self.store.snapshot() as reader:
                row, document = self.load_verified(reader, intent_id, digest=digest, confirmation_scope=confirmation_scope)
                result = self.verified_receipt(reader, row, document) if row["status"] == "consumed" else None
                return CreationResolution(row["status"], result)

    def revoke(self, intent_id: str, *, digest: str, confirmation_scope: str) -> CreationResolution:
        """Withdraw only an unused intent; this does not cancel an existing Run."""
        with self.runs.operation():
            with self.store.transaction() as tx:
                row, _document = self.load_verified(tx, intent_id, digest=digest, confirmation_scope=confirmation_scope)
                if row["status"] == "consumed":
                    raise AdmissionDenied("RUN_CREATION_ALREADY_CONSUMED")
                if row["status"] == "revoked":
                    return CreationResolution("revoked", None)
                self.require_original(tx, row)
                tx.revoke(intent_id, utc_timestamp(self.now()))
                self.runs.require_ready()
                tx.commit()
                return CreationResolution("revoked", None)
