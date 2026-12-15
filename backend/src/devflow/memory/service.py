"""Explicit local memory commands and scope-filtered reads."""

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
import logging
import sqlite3
from typing import cast
from uuid import uuid4

from devflow.infrastructure.sqlite import SqliteDatabase, request_digest
from devflow.infrastructure.sqlite.database import SqliteUnitOfWork
from devflow.memory.models import (
    MemoryAccess, MemoryDetails, MemoryKind, MemoryRecord, MemoryScope, MemoryScopeType,
    MemorySource, MemoryStatus,
)
from devflow.application.common.errors import StorageError

from devflow.application.memory.policy import (
    MemoryConflict as MemoryConflict,
    MemoryIntentRequired as MemoryIntentRequired,
    MemoryNotFound as MemoryNotFound,
    MemoryOperationError as MemoryOperationError,
    MemoryScopeError as MemoryScopeError,
    SensitiveMemoryError as SensitiveMemoryError,
    identifier as _identifier,
    require_intent as _require_intent,
    revision as _revision,
    limit as _limit,
    timestamp as _timestamp,
    utc_now as _utc_now,
    validate_text as _validate_text,
    receipt_key as _receipt_key,
    search_terms as _search_terms,
    KINDS as _KINDS,
)
from devflow.infrastructure.sqlite.repositories import memory as records
from devflow.infrastructure.sqlite.repositories.memory import (
    SqlReader as _SqlReader, forget_record as _forget_record, recall_allowed as _recall_allowed,
    require_workspace as _require_workspace, retire as _retire,
)


def _require_scope(access: MemoryAccess, scope: MemoryScope) -> None:
    if not isinstance(access, MemoryAccess):
        raise TypeError("Memory requires authorized scope grants")
    if not isinstance(scope, MemoryScope) or scope.type not in ("user", "workspace"):
        raise MemoryScopeError("Expected a user or workspace scope")
    _identifier(scope.id)
    authorized = scope.id == access.user_id if scope.type == "user" else scope.id in access.workspace_ids
    if not authorized:
        raise MemoryScopeError("Memory scope is unavailable")


def _validated_details(details: MemoryDetails) -> dict[str, object]:
    _validate_text(details.title, 1, 256)
    _validate_text(details.content, 1, 4096)
    _validate_text(details.keywords, 0, 512)
    _validate_text(details.applies_when, 0, 1024)
    values = asdict(details)
    values["expires_at"] = None if details.expires_at is None else _timestamp(details.expires_at)
    return values


def _record(row: sqlite3.Row) -> MemoryRecord:
    return MemoryRecord(
        memory_id=row["memory_id"], revision=row["revision"], schema_version=row["schema_version"],
        kind=cast(MemoryKind, row["kind"]), scope=MemoryScope(cast(MemoryScopeType, row["scope_type"]), row["scope_id"]),
        title=row["title"], content=row["content"], content_sha256=row["content_sha256"],
        keywords=row["keywords"], applies_when=row["applies_when"],
        source=MemorySource(row["source_kind"], row["source_ref"], row["source_sha256"]),
        evidence_class=row["evidence_class"], status=cast(MemoryStatus, row["status"]),
        validity_version=row["validity_version"],
        verified_at=None if row["verified_at"] is None else datetime.fromisoformat(row["verified_at"]),
        expires_at=None if row["expires_at"] is None else datetime.fromisoformat(row["expires_at"]),
        created_at=datetime.fromisoformat(row["created_at"]), updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _find_record(reader: _SqlReader, scope: MemoryScope, memory_id: str, revision: int | None) -> MemoryRecord:
    return _record(records.find_record(reader, scope, memory_id, revision))


def _insert(
    tx: SqliteUnitOfWork, scope: MemoryScope, memory_id: str, revision: int, kind: MemoryKind,
    details: MemoryDetails, *, now: str, source_digest: str, validity_version: int,
) -> MemoryRecord:
    return _record(records.insert(tx, scope, memory_id, revision, kind, details, now=now,
                                  source_digest=source_digest, validity_version=validity_version))


def _current_revision(
    tx: SqliteUnitOfWork, scope: MemoryScope, memory_id: str, expected_revision: int,
) -> MemoryRecord:
    current = _find_record(tx, scope, memory_id, None)
    if current.revision != expected_revision or current.status != "active":
        raise MemoryConflict("Memory revision is no longer active")
    return current


def _receipt_scope(scope: MemoryScope) -> str:
    return f"memory:{scope.type}:{scope.id}"


def _receipt_record(
    tx: SqliteUnitOfWork, scope: MemoryScope, body: object,
) -> MemoryRecord:
    if not isinstance(body, dict) or type(body.get("memory_id")) is not str or type(body.get("revision")) is not int:
        raise StorageError("Memory receipt is invalid")
    return _find_record(tx, scope, body["memory_id"], body["revision"])


def _notify_commit(callback: Callable[[MemoryScope], None] | None, scope: MemoryScope) -> None:
    if callback is None or scope.type != "workspace":
        return
    try:
        callback(scope)
    except Exception:
        # A derived index failure cannot undo or misreport an authoritative commit.
        logging.getLogger(__name__).warning("Memory index notification failed")


class MemoryService:
    """Local use cases for trusted callers with pre-authorized scope grants.

    Bind per authenticated request or user action. Search returns user-asserted
    reference material. This service has no model or run-time consumer.
    """

    def __init__(
        self, database: SqliteDatabase, *, access: MemoryAccess, clock: Callable[[], datetime] = _utc_now,
        on_commit: Callable[[MemoryScope], None] | None = None,
    ) -> None:
        if not isinstance(access, MemoryAccess):
            raise TypeError("Memory requires authorized scope grants")
        self._database, self._access, self._clock = database, access, clock
        self._on_commit = on_commit

    def _authorize(self, scope: MemoryScope) -> None:
        _require_scope(self._access, scope)

    def save(
        self, *, scope: MemoryScope, kind: MemoryKind, details: MemoryDetails,
        idempotency_key: str, user_intent: bool = False,
    ) -> MemoryRecord:
        _require_intent(user_intent)
        self._authorize(scope)
        key = _receipt_key(idempotency_key)
        if kind not in _KINDS:
            raise ValueError("Unsupported memory kind")
        request = {"operation": "save", "scope": asdict(scope), "kind": kind, "details": _validated_details(details)}
        with self._database.transaction() as tx:
            _require_workspace(tx, scope)
            receipt = tx.find_receipt(_receipt_scope(scope), key, request)
            if receipt is not None:
                return _receipt_record(tx, scope, receipt.response_body)
            now = _timestamp(self._clock())
            result = _insert(
                tx, scope, "memory_" + uuid4().hex, 1, kind, details,
                now=now, source_digest=request_digest(request), validity_version=1,
            )
            tx.store_receipt(_receipt_scope(scope), key, request, 201,
                             {"memory_id": result.memory_id, "revision": result.revision}, now)
            tx.commit()
        _notify_commit(self._on_commit, scope)
        return result

    def revise(
        self, *, scope: MemoryScope, memory_id: str, expected_revision: int, details: MemoryDetails,
        idempotency_key: str, user_intent: bool = False,
    ) -> MemoryRecord:
        _require_intent(user_intent)
        self._authorize(scope)
        key = _receipt_key(idempotency_key)
        request = {
            "operation": "revise", "scope": asdict(scope), "memory_id": _identifier(memory_id),
            "expected_revision": _revision(expected_revision), "details": _validated_details(details),
        }
        with self._database.transaction() as tx:
            _require_workspace(tx, scope)
            receipt = tx.find_receipt(_receipt_scope(scope), key, request)
            if receipt is not None:
                return _receipt_record(tx, scope, receipt.response_body)
            current = _current_revision(tx, scope, memory_id, expected_revision)
            now = _timestamp(self._clock())
            _retire(tx, current, "superseded", now)
            result = _insert(
                tx, scope, memory_id, expected_revision + 1, current.kind, details,
                now=now, source_digest=request_digest(request), validity_version=current.validity_version + 1,
            )
            tx.store_receipt(_receipt_scope(scope), key, request, 200,
                             {"memory_id": result.memory_id, "revision": result.revision}, now)
            tx.commit()
        _notify_commit(self._on_commit, scope)
        return result

    def revoke(
        self, *, scope: MemoryScope, memory_id: str, expected_revision: int, user_intent: bool = False,
    ) -> None:
        _require_intent(user_intent)
        self._authorize(scope)
        _identifier(memory_id)
        _revision(expected_revision)
        with self._database.transaction() as tx:
            _require_workspace(tx, scope)
            current = _find_record(tx, scope, memory_id, None)
            if current.revision != expected_revision:
                raise MemoryConflict("Memory revision is no longer current")
            if current.status == "revoked":
                return
            _retire(tx, current, "revoked", _timestamp(self._clock()))
            tx.commit()
        _notify_commit(self._on_commit, scope)

    def forget(self, *, scope: MemoryScope, memory_id: str, user_intent: bool = False) -> None:
        _require_intent(user_intent)
        self._authorize(scope)
        _identifier(memory_id)
        with self._database.transaction() as tx:
            _require_workspace(tx, scope)
            if not _forget_record(tx, scope, memory_id, _timestamp(self._clock())):
                return
            tx.commit()
        _notify_commit(self._on_commit, scope)

    def set_recall_enabled(
        self, *, scope: MemoryScope, enabled: bool, idempotency_key: str, user_intent: bool = False,
    ) -> None:
        _require_intent(user_intent)
        self._authorize(scope)
        key = _receipt_key(idempotency_key)
        if type(enabled) is not bool:
            raise ValueError("Expected a boolean recall setting")
        request = {"operation": "set_recall_enabled", "scope": asdict(scope), "enabled": enabled}
        with self._database.transaction() as tx:
            _require_workspace(tx, scope)
            if tx.find_receipt(_receipt_scope(scope), key, request) is not None:
                return
            now = _timestamp(self._clock())
            records.set_recall(tx, scope, enabled, now)
            tx.store_receipt(_receipt_scope(scope), key, request, 204, {}, now)
            tx.commit()
        _notify_commit(self._on_commit, scope)

    def get(self, *, scope: MemoryScope, memory_id: str, revision: int | None = None) -> MemoryRecord:
        """Inspect a record, including retained inactive revisions."""
        self._authorize(scope)
        _identifier(memory_id)
        if revision is not None:
            _revision(revision)
        with self._database.snapshot() as reader:
            _require_workspace(reader, scope)
            return _find_record(reader, scope, memory_id, revision)

    def list(
        self, *, scope: MemoryScope, include_inactive: bool = False, limit: int = 100,
    ) -> tuple[MemoryRecord, ...]:
        self._authorize(scope)
        with self._database.snapshot() as reader:
            _require_workspace(reader, scope)
            rows = records.list_records(reader, scope, include_inactive, _limit(limit))
        return tuple(_record(row) for row in rows)

    def search(self, *, scope: MemoryScope, query: str, limit: int = 20) -> tuple[MemoryRecord, ...]:
        """Return bounded active matches for an explicit search in one scope."""
        self._authorize(scope)
        limit = _limit(limit)
        match = _search_terms(query)
        with self._database.snapshot() as reader:
            _require_workspace(reader, scope)
            if match is None or not _recall_allowed(reader, scope):
                return ()
            rows = records.search(reader, scope, _timestamp(self._clock()), match, limit)
        return tuple(_record(row) for row in rows)


def verify_search_index(database: SqliteDatabase) -> None:
    with database.transaction() as tx:
        records.verify_search_index(tx)


def rebuild_search_index(database: SqliteDatabase) -> int:
    with database.transaction() as tx:
        count = records.rebuild_search_index(tx)
        tx.commit()
        return count
