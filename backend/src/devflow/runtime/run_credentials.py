"""Single-install, in-memory credentials for one consumed native Run intent."""

from __future__ import annotations

from dataclasses import dataclass, field
import sqlite3
from threading import RLock
from uuid import uuid4

from contracts.validation import loads
from devflow.infrastructure.credentials.persistent import PersistentCredentialResolver, SqliteProviderConfigurations
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.database import request_digest
from devflow.runtime.model_dispatch import FrozenModelDispatchSpec
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.credentials import ProviderBinding, SecretValue
from devflow.application.models.ports import ModelBinding
from devflow.application.common.errors import StorageError
from devflow.runtime.run_creation_intents import RunCreationIntentService
from devflow.application.runs.snapshots import encode_snapshot as _encode, snapshot_hash as _hash
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler


MAX_SECRET_BYTES = 4096
_PROFILE_FIELDS = ("provider_binding", "model_binding", "tool_catalog", "max_output_tokens",
                   "timeout_seconds", "streaming", "capacity", "estimate_policy")
_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


@dataclass(frozen=True, slots=True)
class _Entry:
    request: bytes
    response: bytes
    secret: SecretValue = field(repr=False, compare=False)


class RunCredentialStore:
    """A durable non-secret receipt prevents reinstall after memory is lost.

    Only trusted main send composition may install. An installation
    does not create, schedule or start a Run. The original execution owner seals
    reads before draining and releases references only after its local cleanup.
    Python/HTTP/SDK string copies are not claimed to be physically zeroed.
    """

    def __init__(self, scheduler: RunScheduler, intents: RunCreationIntentService) -> None:
        if (scheduler.owner is not intents.owner or scheduler.database is not intents.database
                or scheduler.health is not intents.runs.health):
            raise ValueError("Run credentials require the original registered owner")
        self.scheduler, self.intents = scheduler, intents
        self._configurations = SqliteProviderConfigurations(scheduler.database)
        self._token = "credentials_" + uuid4().hex
        self._lock = RLock()
        self._entries: dict[str, _Entry] = {}
        self._closed = False
        scheduler.health.register_fault_handler(self.block)

    def _fault(self) -> None:
        if self.scheduler.health.snapshot().status != "storage_fault":
            self.scheduler.health.storage_fault("RUN_CREDENTIAL_STORAGE_UNAVAILABLE")

    def install(self, intent_id: str, *, digest: str, confirmation_scope: str,
                confirmation_id: str, secret: SecretValue) -> str:
        """Attach once, after commit, to the exact still-unstarted confirmed Run.

        Callers must not automatically retry a secret upload. The secretless
        state/creation receipt can be read after an uncertain response instead.
        No hash or serialization operation below receives the secret value.
        """
        self.intents._identifier(confirmation_id)
        if type(secret) is not SecretValue or len(secret.reveal()) > MAX_SECRET_BYTES:
            raise AdmissionDenied("RUN_CREDENTIAL_VALUE_INVALID")
        with self.scheduler.health.lifecycle.operation(), self._lock:
            if self._closed:
                raise AdmissionDenied("RUN_CREDENTIAL_STORE_CLOSED")
            if len(self._entries) >= 64:
                raise AdmissionDenied("RUN_CREDENTIAL_CAPACITY")
            run_id: str | None = None
            inserted = False
            committed = False
            try:
                with self.scheduler.database.transaction() as tx:
                    self.scheduler.require_ready()
                    row, document = self.intents.load_verified(tx, intent_id, digest=digest,
                        confirmation_scope=confirmation_scope)
                    if row["status"] != "consumed":
                        raise AdmissionDenied("RUN_NATIVE_CONFIRMATION_REQUIRED")
                    self.intents._confirmed(tx, row, document, confirmation_id)
                    run_id = row["run_id"]
                    assert run_id is not None
                    self.scheduler._authorize_run(tx, run_id, require_native=True)
                    run = tx.execute("SELECT status,execution_epoch FROM runs WHERE id=?", (run_id,)).fetchone()
                    if run is None or run["status"] != "queued" or run["execution_epoch"] != 0:
                        raise AdmissionDenied("RUN_CREDENTIAL_ALREADY_STARTED")
                    scope = "run_credential:" + run_id
                    if tx.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key='install'",
                                  (scope,)).fetchone() is not None:
                        raise AdmissionDenied("RUN_CREDENTIAL_ALREADY_INSTALLED")
                    profile = document["configuration"]["runtime_profile"]
                    try:
                        self._configurations.require_current(ProviderBinding(**profile["provider_binding"]))
                    except (ValueError, TypeError, KeyError) as error:
                        raise StorageError("RUN_CREDENTIAL_CONFIGURATION_CORRUPT") from error
                    request = {"intent_id": intent_id, "digest": digest,
                        "confirmation_scope": confirmation_scope, "confirmation_id": confirmation_id,
                        "run_id": run_id, "profile_hash": _hash(_encode(profile))}
                    response = {"version": "devflow.run-credential.v1", "run_id": run_id,
                        "instance_id": self.intents.owner.instance_id, "worker_id": self.intents.owner.worker_id,
                        "store_token": self._token, "slot_id": "credential_" + uuid4().hex}
                    tx.store_receipt(scope, "install", request, 201, response, utc_timestamp(self.scheduler.clock()))
                    self._entries[run_id] = _Entry(_encode(request).encode(), _encode(response).encode(), secret)
                    inserted = True
                    self.scheduler.require_ready()
                    tx.commit()
                    committed = True
                    return run_id
            except (StorageError, sqlite3.DatabaseError):
                self._fault()
                raise
            finally:
                # A failed/uncertain commit never leaves a usable in-memory grant.
                if inserted and run_id is not None and not committed:
                    self._entries.pop(run_id, None)

    def credentials(self, spec: FrozenModelDispatchSpec) -> BoundModelCredentials:
        value = spec.document()
        resolver = _RunResolver(self, spec)
        return BoundModelCredentials(ProviderBinding(**value["provider_binding"]),
                                     ModelBinding(**value["model_binding"]), resolver)

    def require_available(self, run_id: str) -> None:
        """Check original local installation before creating any execution claim."""
        self.intents._identifier(run_id)
        with self._lock:
            entry = self._entries.get(run_id)
            if self._closed or entry is None:
                raise AdmissionDenied("RUN_CREDENTIAL_UNAVAILABLE")
        try:
            with self.scheduler.database.transaction() as tx:
                self.scheduler.require_ready()
                self.scheduler._authorize_run(tx, run_id, require_native=True)
                self._verify_receipt(tx, run_id, entry)
            with self._lock:
                if self._closed or self._entries.get(run_id) is not entry:
                    raise AdmissionDenied("RUN_CREDENTIAL_UNAVAILABLE")
        except (StorageError, sqlite3.DatabaseError):
            self._fault()
            raise

    def _read(self, spec: FrozenModelDispatchSpec, reference: str) -> str:
        value = spec.document()
        run_id = value["run_id"]
        with self._lock:
            entry = self._entries.get(run_id)
            if self._closed or entry is None:
                raise AdmissionDenied("RUN_CREDENTIAL_UNAVAILABLE")
        try:
            with self.scheduler.health.lifecycle.operation(), self.scheduler.database.transaction() as tx:
                self.scheduler.require_ready()
                self.scheduler._authorize_run(tx, run_id, require_native=True)
                run = tx.execute("SELECT status,cancel_requested_at FROM runs WHERE id=?", (run_id,)).fetchone()
                if run is None or run["status"] in _TERMINAL or run["cancel_requested_at"] is not None:
                    raise AdmissionDenied("RUN_CREDENTIAL_NOT_EXECUTABLE")
                configuration = self.intents.runs.configuration(run_id)
                profile = configuration["runtime_profile"]
                if (any(_encode(profile[key]) != _encode(value[key]) for key in _PROFILE_FIELDS)
                        or reference != profile["provider_binding"]["credential_ref"]):
                    raise AdmissionDenied("RUN_CREDENTIAL_SCOPE_MISMATCH")
                request = loads(entry.request)
                if (request["profile_hash"] != _hash(_encode(profile))
                        or request["intent_id"] != configuration["creation_intent_id"]
                        or request["digest"] != configuration["creation_intent_hash"]):
                    raise StorageError("RUN_CREDENTIAL_BINDING_CORRUPT")
                self._verify_receipt(tx, run_id, entry)
            with self._lock:
                if self._closed or self._entries.get(run_id) is not entry:
                    raise AdmissionDenied("RUN_CREDENTIAL_UNAVAILABLE")
                return entry.secret.reveal()
        except (StorageError, sqlite3.DatabaseError):
            self._fault()
            raise

    @staticmethod
    def _verify_receipt(reader: SqliteUnitOfWork | sqlite3.Connection, run_id: str, entry: _Entry) -> None:
        row = reader.execute("SELECT * FROM command_receipts WHERE scope=? AND idempotency_key='install'",
                             ("run_credential:" + run_id,)).fetchone()
        if (row is None or row["response_status"] != 201
                or row["request_hash"] != request_digest(loads(entry.request))
                or row["response_body"].encode() != entry.response):
            raise StorageError("RUN_CREDENTIAL_RECEIPT_CORRUPT")

    def state(self, run_id: str) -> str:
        """Secretless local availability, never a grant or a restart instruction."""
        self.intents._identifier(run_id)
        with self._lock:
            entry = self._entries.get(run_id)
            closed = self._closed
        try:
            with self.scheduler.database.snapshot() as reader:
                if entry is not None:
                    self._verify_receipt(reader, run_id, entry)
                    return "blocked" if closed else "installed"
                row = reader.execute("SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key='install'",
                                     ("run_credential:" + run_id,)).fetchone()
                return "unavailable" if row is not None else "absent"
        except (StorageError, sqlite3.DatabaseError):
            self._fault()
            raise

    def block(self) -> None:
        with self._lock:
            self._closed = True

    def _release(self, run_id: str) -> None:
        with self._lock:
            self._entries.pop(run_id, None)

    def _release_all(self) -> None:
        with self._lock:
            if not self._closed:
                raise AdmissionDenied("RUN_CREDENTIAL_STORE_NOT_CLOSED")
            self._entries.clear()


class _RunResolver:
    def __init__(self, store: RunCredentialStore, spec: FrozenModelDispatchSpec) -> None:
        self.store, self.spec = store, spec
        self.resolver = PersistentCredentialResolver(store._configurations,
            secret_reader=lambda reference: store._read(spec, reference))

    def resolve(self, binding: ProviderBinding) -> SecretValue:
        if binding != ProviderBinding(**self.spec.document()["provider_binding"]):
            raise AdmissionDenied("RUN_CREDENTIAL_SCOPE_MISMATCH")
        try:
            try:
                return self.resolver.resolve(binding)
            except (ValueError, TypeError, KeyError) as error:
                # Both current-configuration checks decode persistent rows.
                # A valid changed/revoked binding has its own business refusal.
                raise StorageError("RUN_CREDENTIAL_CONFIGURATION_CORRUPT") from error
        except (StorageError, sqlite3.DatabaseError):
            self.store._fault()
            raise
