"""Memory records, tombstones and derived FTS rows in caller-owned transactions."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import sqlite3
from typing import Protocol, cast

from devflow.application.common.errors import StorageError
from devflow.application.common.ports import BusinessUnitOfWork
from devflow.application.memory.policy import MemoryNotFound, MemoryScopeError, timestamp
from devflow.infrastructure.sqlite.database import SqliteDatabase, SqliteUnitOfWork

from devflow.application.memory.models import (
    MemoryDetails, MemoryKind, MemoryRecord, MemoryScope, MemoryScopeType, MemorySource, MemoryStatus,
)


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


class SqlReader(Protocol):
    def execute(self, sql: str, parameters: Sequence[object], /) -> sqlite3.Cursor: ...


def require_workspace(reader: SqlReader, scope: MemoryScope) -> None:
    if scope.type == "workspace" and reader.execute(
        "SELECT 1 FROM workspaces WHERE id=?", (scope.id,),
    ).fetchone() is None:
        raise MemoryScopeError("Memory workspace is unavailable")


def recall_allowed(reader: SqlReader, scope: MemoryScope) -> bool:
    setting = reader.execute(
        "SELECT recall_enabled FROM memory_scope_settings WHERE scope_type=? AND scope_id=?", (scope.type, scope.id),
    ).fetchone()
    return setting is None or bool(setting["recall_enabled"])


def _verify_search_index(tx: SqliteUnitOfWork) -> None:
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


def _rebuild_search_index(tx: SqliteUnitOfWork) -> int:
    tx.execute("INSERT INTO memory_records_fts(memory_records_fts, rank) VALUES ('secure-delete', 1)")
    tx.execute("DELETE FROM memory_records_fts")
    inserted = tx.execute(
        """INSERT INTO memory_records_fts(rowid, title, content, keywords)
           SELECT ordinal, title, content, keywords FROM memory_records WHERE status='active'""",
    )
    tx.execute("INSERT INTO memory_records_fts(memory_records_fts) VALUES ('integrity-check')")
    return inserted.rowcount


class SqliteMemoryReader:
    def __init__(self, reader: SqlReader) -> None:
        self._reader = reader

    def require_workspace(self, scope: MemoryScope) -> None:
        require_workspace(self._reader, scope)

    def recall_allowed(self, scope: MemoryScope) -> bool:
        return recall_allowed(self._reader, scope)

    def find_record(self, scope: MemoryScope, memory_id: str, revision: int | None) -> MemoryRecord:
        row = self._reader.execute(
            """SELECT * FROM memory_records
               WHERE scope_type=? AND scope_id=? AND memory_id=? AND (? IS NULL OR revision=?)
               ORDER BY revision DESC LIMIT 1""",
            (scope.type, scope.id, memory_id, revision, revision),
        ).fetchone()
        if row is None:
            raise MemoryNotFound("Memory is unavailable in this scope")
        return _record(row)


    def list_records(self, scope: MemoryScope, include_inactive: bool, limit: int) -> tuple[MemoryRecord, ...]:
        rows = self._reader.execute(
            """SELECT * FROM memory_records
               WHERE scope_type=? AND scope_id=? AND (? OR status='active')
               ORDER BY updated_at DESC, memory_id, revision DESC LIMIT ?""",
            (scope.type, scope.id, include_inactive, limit),
        ).fetchall()
        return tuple(_record(row) for row in rows)


    def search(self, scope: MemoryScope, now: str, match: str, limit: int) -> tuple[MemoryRecord, ...]:
        rows = self._reader.execute(
            """SELECT m.* FROM memory_records_fts
               JOIN memory_records m ON m.ordinal=memory_records_fts.rowid
               WHERE m.scope_type=? AND m.scope_id=? AND m.status='active'
                 AND (m.expires_at IS NULL OR m.expires_at>?) AND memory_records_fts MATCH ?
               ORDER BY m.updated_at DESC, m.memory_id, m.revision DESC LIMIT ?""",
            (scope.type, scope.id, now, match, limit),
        ).fetchall()
        return tuple(_record(row) for row in rows)


class SqliteMemoryWriter(SqliteMemoryReader):
    def __init__(self, tx: SqliteUnitOfWork) -> None:
        super().__init__(tx)
        self._tx = tx

    def insert(
        self, scope: MemoryScope, memory_id: str, revision: int, kind: MemoryKind,
        details: MemoryDetails, *, now: str, source_digest: str, validity_version: int,
    ) -> MemoryRecord:
        expires = None if details.expires_at is None else timestamp(details.expires_at)
        row = self._tx.execute(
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


    def retire(
        self, current: MemoryRecord, status: MemoryStatus, now: str,
    ) -> None:
        self._tx.execute(
            """UPDATE memory_records SET status=?, validity_version=validity_version+1, updated_at=?
               WHERE scope_type=? AND scope_id=? AND memory_id=? AND revision=?""",
            (status, now, current.scope.type, current.scope.id, current.memory_id, current.revision),
        )


    def forget_record(self, scope: MemoryScope, memory_id: str, now: str) -> bool:
        parameters = (scope.type, scope.id, memory_id)
        if self._tx.execute(
            "SELECT 1 FROM memory_tombstones WHERE scope_type=? AND scope_id=? AND memory_id=?", parameters,
        ).fetchone() is not None:
            return False
        tombstone = self._tx.execute(
            """INSERT INTO memory_tombstones(memory_id, scope_type, scope_id, forgotten_at)
               SELECT memory_id, scope_type, scope_id, ? FROM memory_records
               WHERE scope_type=? AND scope_id=? AND memory_id=? LIMIT 1""",
            (now, *parameters),
        )
        if tombstone.rowcount == 0:
            raise MemoryNotFound("Memory is unavailable in this scope")
        self._tx.execute("DELETE FROM memory_records WHERE scope_type=? AND scope_id=? AND memory_id=?", parameters)
        return True


    def set_recall(self, scope: MemoryScope, enabled: bool, now: str) -> None:
        self._tx.execute(
            """INSERT INTO memory_scope_settings(scope_type, scope_id, recall_enabled, updated_at)
               VALUES (?, ?, ?, ?) ON CONFLICT(scope_type, scope_id) DO UPDATE
               SET recall_enabled=excluded.recall_enabled, updated_at=excluded.updated_at""",
            (scope.type, scope.id, enabled, now),
        )


class SqliteMemoryStore:
    """Bind the repository and command receipts to the same Unit of Work."""

    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    @contextmanager
    def snapshot(self) -> Iterator[SqliteMemoryReader]:
        with self._database.snapshot() as reader:
            yield SqliteMemoryReader(reader)

    @contextmanager
    def transaction(self) -> Iterator[tuple[BusinessUnitOfWork, SqliteMemoryWriter]]:
        with self._database.transaction() as tx:
            yield tx, SqliteMemoryWriter(tx)


def verify_search_index(database: SqliteDatabase) -> None:
    with database.transaction() as tx:
        _verify_search_index(tx)


def rebuild_search_index(database: SqliteDatabase) -> int:
    with database.transaction() as tx:
        count = _rebuild_search_index(tx)
        tx.commit()
        return count
