"""Durable, exact Run creation intents for a trusted native confirmation caller."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
import sqlite3
from typing import Any, Literal, cast
from uuid import uuid4

from contracts.validation import loads, validate
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.database import request_digest
from devflow.runtime.owners import BackendOwner
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.storage import IdempotencyConflict, StorageError
from devflow.runtime.run_profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunCreationError, RunService, _encode, _hash
from devflow.runtime.scheduler import _stamp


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

    Trusted composition supplies the original native document scope and calls
    confirm only after its native dialog succeeds. This service creates queued
    Runs; execution admission and consumed-grant revocation are separate gates.
    """

    def __init__(self, runs: RunService, profiles: TrustedRunProfiles, owner: BackendOwner, *,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        if (runs._database is not owner.database or runs._health is None
                or type(profiles) is not TrustedRunProfiles or not callable(clock)):
            raise ValueError("Creation intents require the original registered owner and shared health")
        self.runs, self.profiles, self.owner = runs, profiles, owner
        self.database, self.clock = owner.database, clock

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

    @staticmethod
    def _document(row: sqlite3.Row) -> dict[str, Any]:
        try:
            if (len(row["document"].encode("utf-8")) > 8 * 1024 * 1024
                    or _hash(row["document"]) != row["document_hash"]):
                raise ValueError("Stored intent bytes differ")
            document = loads(row["document"])
            if (not isinstance(document, dict) or _encode(document) != row["document"]
                    or document["version"] != "devflow.run-creation-intent.v1"
                    or any(document[key] != row[key] for key in (
                        "id", "session_id", "idempotency_key", "worker_id", "instance_id",
                        "confirmation_scope", "created_at", "expires_at"))):
                raise ValueError("Stored intent binding differs")
            return cast(dict[str, Any], document)
        except (ValueError, KeyError, TypeError, RunCreationError) as error:
            raise StorageError("RUN_CREATION_INTENT_CORRUPT") from error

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
        self.runs._ready()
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
        self.runs._validate_creation(session_id, request, idempotency_key)
        self._identifier(confirmation_scope)
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 300:
            raise ValueError("Intent lifetime must be an integer in [1, 300]")
        request = loads(_encode(request))
        with self.runs._operation():
            with self.database.transaction() as tx:
                self.runs._ready()
                self._require_owner(tx)
                existing = self._existing(tx, session_id, idempotency_key, request, confirmation_scope)
                if existing is not None:
                    return existing
            prepared = self.runs.prepare_profiled(session_id, request,
                profile=self.profiles.select(request["model"]))
            configuration = loads(prepared.configuration)
            with self.database.transaction() as tx:
                self.runs._ready()
                self._require_owner(tx)
                existing = self._existing(tx, session_id, idempotency_key, request, confirmation_scope)
                if existing is not None:
                    return existing
                self.runs._recheck(tx, session_id, configuration, prepared.binding)
                sources = self.runs._sources(tx, session_id, request.get("source_message_ids", []))
                now = self._now()
                document = {"version": "devflow.run-creation-intent.v1", "id": "creation_" + uuid4().hex,
                    "session_id": session_id, "idempotency_key": idempotency_key,
                    "worker_id": self.owner.worker_id, "instance_id": self.owner.instance_id,
                    "backend_identity": asdict(self.owner.identity), "storage_binding": self.owner.storage_binding,
                    "confirmation_scope": confirmation_scope, "request": request,
                    "configuration": configuration, "sources": sources,
                    "created_at": _stamp(now), "expires_at": _stamp(now + timedelta(seconds=ttl_seconds))}
                encoded = _encode(document)
                digest = _hash(encoded)
                tx.execute("""INSERT INTO run_creation_intents(id,session_id,idempotency_key,worker_id,
                    instance_id,confirmation_scope,document,document_hash,created_at,expires_at,status)
                    VALUES(?,?,?,?,?,?,?,?,?,?,'prepared')""", (document["id"], session_id, idempotency_key,
                        self.owner.worker_id, self.owner.instance_id, confirmation_scope, encoded, digest,
                        document["created_at"], document["expires_at"]))
                self.runs._ready()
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
        """The trusted caller attests native confirmation of this exact digest."""
        self._identifier(confirmation_id)
        with self.runs._operation():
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
                result = self.runs._create_in(tx, document["session_id"], document["request"],
                    idempotency_key=document["idempotency_key"], prepared=prepared,
                    creation_intent_id=intent_id, expected_sources=_encode(document["sources"]))
                self._unused(row)
                tx.execute("""UPDATE run_creation_intents SET status='consumed',run_id=?,confirmation_id=?,
                    receipt_hash=?,consumed_at=? WHERE id=? AND status='prepared'""",
                    (result["id"], confirmation_id, _hash(_encode(result)), _stamp(self._now()), intent_id))
                self.runs._ready()
                tx.commit()
                return result

    def _confirmed(self, reader: SqliteUnitOfWork | sqlite3.Connection, row: sqlite3.Row,
                   document: dict[str, Any], confirmation_id: str) -> dict[str, Any]:
        if row["confirmation_id"] != confirmation_id:
            raise AdmissionDenied("RUN_CREATION_CONFIRMATION_MISMATCH")
        return self._receipt(reader, row, document)

    def _receipt(self, reader: SqliteUnitOfWork | sqlite3.Connection, row: sqlite3.Row,
                 document: dict[str, Any]) -> dict[str, Any]:
        receipt = reader.execute("SELECT * FROM command_receipts WHERE scope=? AND idempotency_key=?",
            ("create_run:" + row["session_id"], row["idempotency_key"])).fetchone()
        config = reader.execute("SELECT * FROM run_configurations WHERE run_id=?", (row["run_id"],)).fetchone()
        inputs = reader.execute("SELECT * FROM run_inputs WHERE run_id=?", (row["run_id"],)).fetchone()
        if (receipt is None or config is None or inputs is None
                or receipt["response_status"] != 201 or receipt["request_hash"] != request_digest(document["request"])
                or _hash(receipt["response_body"]) != row["receipt_hash"]
                or _hash(config["config_snapshot"]) != config["config_hash"]
                or _hash(inputs["input_snapshot"]) != inputs["input_hash"]):
            raise StorageError("RUN_CREATION_RECEIPT_CORRUPT")
        original, configuration, source = (loads(receipt["response_body"]),
            loads(config["config_snapshot"]), loads(inputs["input_snapshot"]))
        if (original.get("id") != row["run_id"] or original.get("session_id") != row["session_id"]
                or configuration.get("creation_intent_id") != row["id"]
                or configuration.get("creation_intent_hash") != row["document_hash"]
                or any(_encode(configuration.get(key)) != _encode(value)
                       for key, value in document["configuration"].items())
                or _encode(source.get("source_messages")) != _encode(document["sources"])
                or source.get("trigger_message", {}).get("content") != document["request"]["text"]
                or source.get("config_hash") != config["config_hash"]):
            raise StorageError("RUN_CREATION_RECEIPT_CORRUPT")
        return cast(dict[str, Any], original)

    def resolve(self, intent_id: str, *, digest: str, confirmation_scope: str) -> CreationResolution:
        """Read only the original intent/receipt, including after expiry or restart.

        The trusted caller must retain the exact scope and digest. This never
        prepares, refreshes, confirms, schedules, or guesses a Run from a Session.
        """
        with self.runs._operation():
            with self.database.snapshot() as connection:
                row, document = self._load(connection, intent_id, digest=digest, confirmation_scope=confirmation_scope)
                result = self._receipt(connection, row, document) if row["status"] == "consumed" else None
                return CreationResolution(row["status"], result)

    def revoke(self, intent_id: str, *, digest: str, confirmation_scope: str) -> CreationResolution:
        """Withdraw only an unused intent; this does not cancel an existing Run."""
        with self.runs._operation():
            with self.database.transaction() as tx:
                row, document = self._load(tx, intent_id, digest=digest, confirmation_scope=confirmation_scope)
                if row["status"] == "consumed":
                    raise AdmissionDenied("RUN_CREATION_ALREADY_CONSUMED")
                if row["status"] == "revoked":
                    return CreationResolution("revoked", None)
                self._original(tx, row)
                tx.execute("UPDATE run_creation_intents SET status='revoked',revoked_at=? WHERE id=?",
                    (_stamp(self._now()), intent_id))
                self.runs._ready()
                tx.commit()
                return CreationResolution("revoked", None)
