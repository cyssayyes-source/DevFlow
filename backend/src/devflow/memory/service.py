"""Explicit local memory commands and scope-filtered reads."""

from collections.abc import Callable, Sequence
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import logging
import re
import sqlite3
from typing import Protocol, cast
from uuid import uuid4

from devflow.infrastructure.sqlite import SqliteDatabase, request_digest
from devflow.infrastructure.sqlite.database import SqliteUnitOfWork
from devflow.memory.models import (
    MemoryAccess, MemoryDetails, MemoryKind, MemoryRecord, MemoryScope, MemoryScopeType,
    MemorySource, MemoryStatus,
)
from devflow.application.common.errors import StorageError

_KINDS = frozenset(("user_preference", "project_convention", "task_experience"))
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_TERM = re.compile(r"[^\W_]+")
_SENSITIVE = re.compile(
    r"-----BEGIN [^\r\n]{0,40}PRIVATE KEY-----"
    r"|\b(?:sk-[\w-]{16,}|github_pat_[\w-]{16,}|gh[pousr]_[\w-]{16,}|xox[baprs]-[\w-]{12,}|AKIA[A-Z0-9]{16})\b"
    r"|\b(?:api[_ -]?key|access[_ -]?token|auth[_ -]?token|password|passwd|secret|(?:set-)?cookie)"
    r"""["']?\s*[:=]\s*\S+"""
    r"|\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"
    r"|://[^/\s:@]+:[^/\s@]+@"
    r"|\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b"
    r"|\b\d{3}-\d{2}-\d{4}\b",
    re.IGNORECASE,
)


class MemoryOperationError(RuntimeError):
    """Base error for explicit memory operations."""


class MemoryConflict(MemoryOperationError):
    """The expected memory revision has changed."""


class MemoryIntentRequired(MemoryOperationError):
    """A mutation requires a deliberate user action."""


class MemoryNotFound(MemoryOperationError):
    """The record is unavailable in the authorized scope."""


class MemoryScopeError(MemoryOperationError):
    """The scope is invalid or unavailable to the caller."""


class SensitiveMemoryError(MemoryOperationError):
    """The requested text resembles sensitive data."""


class _SqlReader(Protocol):
    def execute(self, sql: str, parameters: Sequence[object], /) -> sqlite3.Cursor: ...


def _identifier(value: str) -> str:
    if not isinstance(value, str) or _ID.fullmatch(value) is None:
        raise ValueError("Expected a bounded opaque identifier")
    return value


def _require_intent(user_intent: bool) -> None:
    if user_intent is not True:
        raise MemoryIntentRequired("Memory changes require explicit user intent")


def _revision(value: int) -> int:
    if type(value) is not int or not 1 <= value <= 9007199254740991:
        raise ValueError("Expected a positive memory revision")
    return value


def _limit(value: int) -> int:
    if type(value) is not int or not 1 <= value <= 100:
        raise ValueError("Expected a memory limit from 1 to 100")
    return value


def _timestamp(value: datetime) -> str:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Memory timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _require_workspace(reader: _SqlReader, scope: MemoryScope) -> None:
    if scope.type == "workspace" and reader.execute(
        "SELECT 1 FROM workspaces WHERE id=?", (scope.id,),
    ).fetchone() is None:
        raise MemoryScopeError("Memory workspace is unavailable")


def _require_scope(access: MemoryAccess, scope: MemoryScope) -> None:
    if not isinstance(access, MemoryAccess):
        raise TypeError("Memory requires authorized scope grants")
    if not isinstance(scope, MemoryScope) or scope.type not in ("user", "workspace"):
        raise MemoryScopeError("Expected a user or workspace scope")
    _identifier(scope.id)
    authorized = scope.id == access.user_id if scope.type == "user" else scope.id in access.workspace_ids
    if not authorized:
        raise MemoryScopeError("Memory scope is unavailable")


def _validate_text(value: str, minimum: int, maximum: int) -> None:
    if not isinstance(value, str) or not minimum <= len(value) <= maximum or (minimum and not value.strip()):
        raise ValueError("Memory text is empty or exceeds its length limit")
    if any((ord(char) < 32 and char not in "\r\n\t") or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ValueError("Memory text contains unsupported characters")
    if _SENSITIVE.search(value):
        raise SensitiveMemoryError("Text resembles sensitive data and cannot be saved")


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
    row = reader.execute(
        """SELECT * FROM memory_records
           WHERE scope_type=? AND scope_id=? AND memory_id=? AND (? IS NULL OR revision=?)
           ORDER BY revision DESC LIMIT 1""",
        (scope.type, scope.id, memory_id, revision, revision),
    ).fetchone()
    if row is None:
        raise MemoryNotFound("Memory is unavailable in this scope")
    return _record(row)


def _insert(
    tx: SqliteUnitOfWork, scope: MemoryScope, memory_id: str, revision: int, kind: MemoryKind,
    details: MemoryDetails, *, now: str, source_digest: str, validity_version: int,
) -> MemoryRecord:
    expires = None if details.expires_at is None else _timestamp(details.expires_at)
    row = tx.execute(
        """INSERT INTO memory_records
           (memory_id, revision, schema_version, kind, scope_type, scope_id, title, content, content_sha256,
            keywords, applies_when, source_kind, source_ref, source_sha256, evidence_class, status,
            validity_version, expires_at, created_at, updated_at)
           VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, 'user_request', ?, ?, 'user_asserted', 'active', ?, ?, ?, ?)
           RETURNING *""",
        (memory_id, revision, kind, scope.type, scope.id, details.title, details.content,
         sha256(details.content.encode("utf-8")).hexdigest(), details.keywords, details.applies_when,
         f"{memory_id}:{revision}", source_digest, validity_version, expires, now, now),
    ).fetchone()
    if row is None:
        raise StorageError("Memory write did not return its revision")
    return _record(row)


def _retire(
    tx: SqliteUnitOfWork, current: MemoryRecord, status: MemoryStatus, now: str,
) -> None:
    tx.execute(
        """UPDATE memory_records SET status=?, validity_version=validity_version+1, updated_at=?
           WHERE scope_type=? AND scope_id=? AND memory_id=? AND revision=?""",
        (status, now, current.scope.type, current.scope.id, current.memory_id, current.revision),
    )


def _current_revision(
    tx: SqliteUnitOfWork, scope: MemoryScope, memory_id: str, expected_revision: int,
) -> MemoryRecord:
    current = _find_record(tx, scope, memory_id, None)
    if current.revision != expected_revision or current.status != "active":
        raise MemoryConflict("Memory revision is no longer active")
    return current


def _receipt_scope(scope: MemoryScope) -> str:
    return f"memory:{scope.type}:{scope.id}"


def _receipt_key(key: str) -> str:
    return sha256(_identifier(key).encode("ascii")).hexdigest()


def _receipt_record(
    tx: SqliteUnitOfWork, scope: MemoryScope, body: object,
) -> MemoryRecord:
    if not isinstance(body, dict) or type(body.get("memory_id")) is not str or type(body.get("revision")) is not int:
        raise StorageError("Memory receipt is invalid")
    return _find_record(tx, scope, body["memory_id"], body["revision"])


def _forget_record(tx: SqliteUnitOfWork, scope: MemoryScope, memory_id: str, now: str) -> bool:
    parameters = (scope.type, scope.id, memory_id)
    if tx.execute(
        "SELECT 1 FROM memory_tombstones WHERE scope_type=? AND scope_id=? AND memory_id=?", parameters,
    ).fetchone() is not None:
        return False
    tombstone = tx.execute(
        """INSERT INTO memory_tombstones(memory_id, scope_type, scope_id, forgotten_at)
           SELECT memory_id, scope_type, scope_id, ? FROM memory_records
           WHERE scope_type=? AND scope_id=? AND memory_id=? LIMIT 1""",
        (now, *parameters),
    )
    if tombstone.rowcount == 0:
        raise MemoryNotFound("Memory is unavailable in this scope")
    tx.execute("DELETE FROM memory_records WHERE scope_type=? AND scope_id=? AND memory_id=?", parameters)
    return True


def _search_terms(query: str) -> str | None:
    if not isinstance(query, str) or len(query) > 512:
        raise ValueError("Memory query exceeds its length limit")
    terms = list(dict.fromkeys(_TERM.findall(query)))
    if any(len(term) > 64 for term in terms) or len(terms) > 16:
        raise ValueError("Memory query contains too many or oversized terms")
    return " AND ".join(f'"{term}"*' for term in terms) if terms else None


def _recall_allowed(reader: _SqlReader, scope: MemoryScope) -> bool:
    setting = reader.execute(
        "SELECT recall_enabled FROM memory_scope_settings WHERE scope_type=? AND scope_id=?", (scope.type, scope.id),
    ).fetchone()
    return setting is None or bool(setting["recall_enabled"])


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
            tx.execute(
                """INSERT INTO memory_scope_settings(scope_type, scope_id, recall_enabled, updated_at)
                   VALUES (?, ?, ?, ?) ON CONFLICT(scope_type, scope_id) DO UPDATE
                   SET recall_enabled=excluded.recall_enabled, updated_at=excluded.updated_at""",
                (scope.type, scope.id, enabled, now),
            )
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
            rows = reader.execute(
                """SELECT * FROM memory_records
                   WHERE scope_type=? AND scope_id=? AND (? OR status='active')
                   ORDER BY updated_at DESC, memory_id, revision DESC LIMIT ?""",
                (scope.type, scope.id, include_inactive, _limit(limit)),
            ).fetchall()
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
            rows = reader.execute(
                """SELECT m.* FROM memory_records_fts
                   JOIN memory_records m ON m.ordinal=memory_records_fts.rowid
                   WHERE m.scope_type=? AND m.scope_id=? AND m.status='active'
                     AND (m.expires_at IS NULL OR m.expires_at>?) AND memory_records_fts MATCH ?
                   ORDER BY m.updated_at DESC, m.memory_id, m.revision DESC LIMIT ?""",
                (scope.type, scope.id, _timestamp(self._clock()), match, limit),
            ).fetchall()
        return tuple(_record(row) for row in rows)


def verify_search_index(database: SqliteDatabase) -> None:
    """Check FTS contents before exposing memory management on desktop startup."""
    with database.transaction() as tx:
        tx.execute("INSERT INTO memory_records_fts(memory_records_fts) VALUES ('integrity-check')")
        if tx.execute(
            """SELECT 1 FROM memory_records m LEFT JOIN memory_records_fts f ON f.rowid=m.ordinal
               WHERE m.status='active' AND (f.title IS NOT m.title OR f.content IS NOT m.content
                   OR f.keywords IS NOT m.keywords)
               UNION ALL
               SELECT 1 FROM memory_records_fts f LEFT JOIN memory_records m ON m.ordinal=f.rowid
               WHERE m.status IS NOT 'active' LIMIT 1""",
        ).fetchone() is not None:
            raise StorageError("Memory search index differs from active revisions")


def rebuild_search_index(database: SqliteDatabase) -> int:
    """Repair the derived index within one business transaction."""
    with database.transaction() as tx:
        tx.execute("INSERT INTO memory_records_fts(memory_records_fts, rank) VALUES ('secure-delete', 1)")
        tx.execute("DELETE FROM memory_records_fts")
        inserted = tx.execute(
            """INSERT INTO memory_records_fts(rowid, title, content, keywords)
               SELECT ordinal, title, content, keywords FROM memory_records WHERE status='active'""",
        )
        tx.execute("INSERT INTO memory_records_fts(memory_records_fts) VALUES ('integrity-check')")
        tx.commit()
        return inserted.rowcount
