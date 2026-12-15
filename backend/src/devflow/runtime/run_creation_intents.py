"""Durable, exact Run creation intents for the trusted main send owner."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
import sqlite3
from typing import Any, Literal, cast
from uuid import uuid4

from contracts.validation import loads, validate
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.owners import BackendOwner
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.runtime.run_profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.run_authorization import creation_document, creation_receipt
from devflow.application.runs.snapshots import encode_snapshot as _encode, snapshot_hash as _hash
from devflow.application.runs.create import validate_creation
from devflow.runtime.runs import RunService
from devflow.application.common.time import utc_timestamp


@dataclass(frozen=True, slots=True)
class RunCreationIntent:
    id: str
    sha256: str
    content: bytes

    def document(self) -> dict[str, Any]:
        return cast(dict[str, Any], loads(self.content))


@dataclass(frozen=True, slots=True)
class CreationResolution:
    status: Literal["prepared", "consumed", "revoked"]
    run: dict[str, Any] | None


class RunCreationIntentService:
    """No HTTP/UI authority is inferred from a profile or a confirmation string.

    Trusted composition supplies the original document scope and calls confirm
    for the user's exact send intent. A separate dialog is not required. This service creates queued
    Runs; execution admission and consumed-grant revocation are separate gates.
    """

    def __init__(self, runs: RunService, profiles: TrustedRunProfiles, owner: BackendOwner, *,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 profile_loader: Callable[[], TrustedRunProfiles] | None = None) -> None:
        if (runs._database is not owner.database or runs._health is None
                or type(profiles) is not TrustedRunProfiles or not callable(clock)
                or (profile_loader is not None and not callable(profile_loader))):
            raise ValueError("Creation intents require the original registered owner and shared health")
        self.runs, self.profiles, self.owner = runs, profiles, owner
        self.database, self.clock = owner.database, clock
        self._profile_loader = profile_loader

    @property
    def profile_loader(self) -> Callable[[], TrustedRunProfiles] | None:
        """Trusted dynamic profile source bound by composition."""
        return self._profile_loader

    def _now(self) -> datetime:
        value = self.clock()
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("A timezone-aware trusted clock is required")
        return value.astimezone(timezone.utc)

    @staticmethod
    def _identifier(value: str) -> None:
        validate("common.schema.json", value, "Id", version=2)

    @staticmethod
    def _intent(row: sqlite3.Row) -> RunCreationIntent:
        return RunCreationIntent(row["id"], row["document_hash"], row["document"].encode("utf-8"))

    _document = staticmethod(creation_document)

    def _load(self, reader: SqliteUnitOfWork | sqlite3.Connection, intent_id: str, *,
              digest: str, confirmation_scope: str) -> tuple[sqlite3.Row, dict[str, Any]]:
        self._identifier(intent_id)
        self._identifier(confirmation_scope)
        if (type(digest) is not str or len(digest) != 64
                or any(character not in "0123456789abcdef" for character in digest)):
            raise AdmissionDenied("RUN_CREATION_INTENT_DIGEST_REQUIRED")
        row = reader.execute("SELECT * FROM run_creation_intents WHERE id=?", (intent_id,)).fetchone()
        if row is None:
            raise AdmissionDenied("RUN_CREATION_INTENT_NOT_FOUND")
        document = self._document(row)
        if row["confirmation_scope"] != confirmation_scope or row["document_hash"] != digest:
            raise AdmissionDenied("RUN_CREATION_INTENT_MISMATCH")
        return row, document

    def _require_owner(self, tx: SqliteUnitOfWork) -> None:
        try:
            self.owner.require_current(tx)
        except OSError as error:
            raise StorageError("RUN_CREATION_OWNER_STORAGE_UNAVAILABLE") from error

    def _original(self, tx: SqliteUnitOfWork, row: sqlite3.Row) -> None:
        self.runs.require_ready()
        self._require_owner(tx)
        if (row["worker_id"], row["instance_id"]) != (self.owner.worker_id, self.owner.instance_id):
            raise AdmissionDenied("RUN_CREATION_OWNER_CHANGED")

    def _unused(self, row: sqlite3.Row) -> None:
        if row["status"] != "prepared":
            raise AdmissionDenied("RUN_CREATION_INTENT_REVOKED")
        now = self._now()
        if not datetime.fromisoformat(row["created_at"]) <= now < datetime.fromisoformat(row["expires_at"]):
            raise AdmissionDenied("RUN_CREATION_INTENT_EXPIRED")

    def prepare(self, session_id: str, request: dict[str, Any], *, idempotency_key: str,
                confirmation_scope: str, ttl_seconds: int = 300) -> RunCreationIntent:
        """Pin the exact original request, profile, root and ordered source facts."""
        validate_creation(session_id, request, idempotency_key)
        self._identifier(confirmation_scope)
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 300:
            raise ValueError("Intent lifetime must be an integer in [1, 300]")
        request = loads(_encode(request))
        with self.runs.operation():
            with self.database.transaction() as tx:
                self.runs.require_ready()
                self._require_owner(tx)
                existing = self._existing(tx, session_id, idempotency_key, request, confirmation_scope)
                if existing is not None:
                    return existing
            profiles = self.profiles if self._profile_loader is None else self._profile_loader()
            if type(profiles) is not TrustedRunProfiles:
                raise AdmissionDenied("RUN_PROFILE_LOADER_INVALID")
            prepared = self.runs.prepare_profiled(session_id, request,
                profile=profiles.select(request["model"]))
            configuration = loads(prepared.configuration)
            with self.database.transaction() as tx:
                self.runs.require_ready()
                self._require_owner(tx)
                existing = self._existing(tx, session_id, idempotency_key, request, confirmation_scope)
                if existing is not None:
                    return existing
                self.runs.recheck(tx, session_id, configuration, prepared.binding)
                sources = self.runs.selected_sources(tx, session_id, request)
                now = self._now()
                document = {"version": "devflow.run-creation-intent.v1", "id": "creation_" + uuid4().hex,
                    "session_id": session_id, "idempotency_key": idempotency_key,
                    "worker_id": self.owner.worker_id, "instance_id": self.owner.instance_id,
                    "backend_identity": asdict(self.owner.identity), "storage_binding": self.owner.storage_binding,
                    "confirmation_scope": confirmation_scope, "request": request,
                    "configuration": configuration, "sources": sources,
                    "created_at": utc_timestamp(now), "expires_at": utc_timestamp(now + timedelta(seconds=ttl_seconds))}
                encoded = _encode(document)
                digest = _hash(encoded)
                tx.execute("""INSERT INTO run_creation_intents(id,session_id,idempotency_key,worker_id,
                    instance_id,confirmation_scope,document,document_hash,created_at,expires_at,status)
                    VALUES(?,?,?,?,?,?,?,?,?,?,'prepared')""", (document["id"], session_id, idempotency_key,
                        self.owner.worker_id, self.owner.instance_id, confirmation_scope, encoded, digest,
                        document["created_at"], document["expires_at"]))
                self.runs.require_ready()
                tx.commit()
                return RunCreationIntent(document["id"], digest, encoded.encode("utf-8"))

    def _existing(self, tx: SqliteUnitOfWork, session_id: str, key: str, request: dict[str, Any],
                  scope: str) -> RunCreationIntent | None:
        row = tx.execute("SELECT * FROM run_creation_intents WHERE session_id=? AND idempotency_key=?",
                         (session_id, key)).fetchone()
        if row is not None:
            document = self._document(row)
            if _encode(document["request"]) != _encode(request):
                raise IdempotencyConflict("Creation key is bound to the original intent request")
            if (row["confirmation_scope"], row["worker_id"], row["instance_id"]) != (
                    scope, self.owner.worker_id, self.owner.instance_id):
                raise AdmissionDenied("RUN_CREATION_INTENT_MISMATCH")
            return self._intent(row)
        if tx.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=?",
                      ("create_run:" + session_id, key)).fetchone() is not None:
            raise AdmissionDenied("RUN_CREATION_RECEIPT_CONFLICT")
        return None

    def confirm(self, intent_id: str, *, digest: str, confirmation_scope: str,
                confirmation_id: str) -> dict[str, Any]:
        """The trusted main caller authorizes this exact original send digest."""
        self._identifier(confirmation_id)
        with self.runs.operation():
            with self.database.transaction() as tx:
                row, document = self._load(tx, intent_id, digest=digest, confirmation_scope=confirmation_scope)
                if row["status"] == "consumed":
                    return self._confirmed(tx, row, document, confirmation_id)
                self._original(tx, row)
                self._unused(row)
            # Re-observe the native directory and original immutable catalog before the write transaction.
            profile = FrozenRunProfile(_encode(document["configuration"]["runtime_profile"]).encode("utf-8"))
            prepared = self.runs.prepare_profiled(document["session_id"], document["request"], profile=profile)
            if prepared.configuration != _encode(document["configuration"]):
                raise AdmissionDenied("RUN_CREATION_CONFIGURATION_CHANGED")
            configuration = loads(prepared.configuration)
            configuration.update(creation_intent_id=intent_id, creation_intent_hash=digest)
            prepared = replace(prepared, configuration=_encode(configuration))
            with self.database.transaction() as tx:
                row, document = self._load(tx, intent_id, digest=digest, confirmation_scope=confirmation_scope)
                if row["status"] == "consumed":
                    return self._confirmed(tx, row, document, confirmation_id)
                self._original(tx, row)
                self._unused(row)
                if tx.execute("SELECT 1 FROM run_creation_intents WHERE instance_id=? AND confirmation_scope=? "
                              "AND confirmation_id=?", (row["instance_id"], confirmation_scope, confirmation_id)).fetchone():
                    raise AdmissionDenied("RUN_CREATION_CONFIRMATION_REUSED")
                result = self.runs.stage_creation(tx, document["session_id"], document["request"],
                    idempotency_key=document["idempotency_key"], prepared=prepared,
                    creation_intent_id=intent_id, expected_sources=_encode(document["sources"]))
                self._unused(row)
                tx.execute("""UPDATE run_creation_intents SET status='consumed',run_id=?,confirmation_id=?,
                    receipt_hash=?,consumed_at=? WHERE id=? AND status='prepared'""",
                    (result["id"], confirmation_id, _hash(_encode(result)), utc_timestamp(self._now()), intent_id))
                self.runs.require_ready()
                tx.commit()
                return result

    def _confirmed(self, reader: SqliteUnitOfWork | sqlite3.Connection, row: sqlite3.Row,
                   document: dict[str, Any], confirmation_id: str) -> dict[str, Any]:
        if row["confirmation_id"] != confirmation_id:
            raise AdmissionDenied("RUN_CREATION_CONFIRMATION_MISMATCH")
        return self._receipt(reader, row, document)

    _receipt = staticmethod(creation_receipt)

    def resolve(self, intent_id: str, *, digest: str, confirmation_scope: str) -> CreationResolution:
        """Read only the original intent/receipt, including after expiry or restart.

        The trusted caller must retain the exact scope and digest. This never
        prepares, refreshes, confirms, schedules, or guesses a Run from a Session.
        """
        with self.runs.operation():
            with self.database.snapshot() as connection:
                row, document = self._load(connection, intent_id, digest=digest, confirmation_scope=confirmation_scope)
                result = self._receipt(connection, row, document) if row["status"] == "consumed" else None
                return CreationResolution(row["status"], result)

    def revoke(self, intent_id: str, *, digest: str, confirmation_scope: str) -> CreationResolution:
        """Withdraw only an unused intent; this does not cancel an existing Run."""
        with self.runs.operation():
            with self.database.transaction() as tx:
                row, document = self._load(tx, intent_id, digest=digest, confirmation_scope=confirmation_scope)
                if row["status"] == "consumed":
                    raise AdmissionDenied("RUN_CREATION_ALREADY_CONSUMED")
                if row["status"] == "revoked":
                    return CreationResolution("revoked", None)
                self._original(tx, row)
                tx.execute("UPDATE run_creation_intents SET status='revoked',revoked_at=? WHERE id=?",
                    (utc_timestamp(self._now()), intent_id))
                self.runs.require_ready()
                tx.commit()
                return CreationResolution("revoked", None)
