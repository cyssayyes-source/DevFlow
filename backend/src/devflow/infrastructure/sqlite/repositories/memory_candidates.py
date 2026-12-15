"""Candidate and terminal Run projections in caller-owned transactions."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
import json
import sqlite3
from typing import Literal

from devflow.application.common.errors import StorageError
from devflow.application.common.ports import BusinessUnitOfWork
from devflow.application.memory.ports import MemoryCandidateReader, MemoryCandidateWriter, MemoryReader, MemoryWriter, MemoryCandidateStore
from devflow.application.memory.models import WorkspaceVersion
from devflow.application.memory.policy import MemoryConflict
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.memory import SqliteMemoryReader, SqliteMemoryWriter
from devflow.infrastructure.sqlite.repositories.workspace_memory import binding as workspace_binding
from devflow.application.memory import policy
from devflow.application.memory.models import MemoryCandidate, MemoryDetails, MemoryRecord, MemoryScope, TerminalMemorySource
from devflow.application.memory.policy import MemoryNotFound
from devflow.infrastructure.sqlite import request_digest
from devflow.infrastructure.sqlite.database import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.memory import SqlReader


_CANDIDATES = """SELECT c.*, (
    SELECT json_group_array(path) FROM (
        SELECT path FROM memory_candidate_files WHERE candidate_id=c.id ORDER BY ordinal
    )
) AS source_paths FROM memory_candidates c """


def terminal_source(row: sqlite3.Row) -> TerminalMemorySource:
    facts = [row[field] for field in (
        "workspace_id", "run_id", "event_seq", "event_version", "run_status", "validation_status",
        "finished_at", "result_message_id", "result_version", "result_sha256",
    )]
    return TerminalMemorySource(
        run_id=row["run_id"], event_seq=row["event_seq"], event_version=row["event_version"],
        run_status=row["run_status"], validation_status=row["validation_status"], finished_at=row["finished_at"],
        result_message_id=row["result_message_id"], result_version=row["result_version"],
        result_sha256=row["result_sha256"], sha256=request_digest(facts),
    )


def terminal(reader: SqlReader, workspace_id: str, run_id: str) -> TerminalMemorySource:
    row = reader.execute(
        """SELECT * FROM memory_terminal_run_sources WHERE workspace_id=? AND run_id=?
           ORDER BY event_seq DESC LIMIT 1""",
        (workspace_id, run_id),
    ).fetchone()
    if row is None:
        raise MemoryNotFound("A durable terminal outcome is unavailable in this workspace")
    return terminal_source(row)


def _details(row: sqlite3.Row) -> MemoryDetails:
    expires_at = row["expires_at"]
    return MemoryDetails(row["title"], row["content"], row["keywords"], row["applies_when"],
                         None if expires_at is None else datetime.fromisoformat(expires_at))


def _candidate(row: sqlite3.Row, source_paths: tuple[str, ...] = ()) -> MemoryCandidate:
    pending = row["status"] == "candidate"
    related = None if row["related_id"] is None else (row["related_id"], row["related_revision"])
    return MemoryCandidate(
        id=row["id"], scope=MemoryScope("workspace", row["workspace_id"]), details=_details(row) if pending else None,
        source=TerminalMemorySource(
            row["run_id"], row["event_seq"], row["event_version"], row["run_status"],
            row["validation_status"], row["finished_at"], row["result_message_id"], row["result_version"],
            row["result_sha256"], row["event_sha256"],
        ),
        workspace_sha256=row["workspace_sha256"], status=row["status"],
        review=row["review_kind"] if pending else "closed", related=related,
        created_at=datetime.fromisoformat(row["created_at"]),
        source_paths=source_paths,
    )


def _published_candidate(row: sqlite3.Row) -> MemoryCandidate:
    return _candidate(row, tuple(json.loads(row["source_paths"])))


def related(
    reader: SqlReader, scope: MemoryScope, details: MemoryDetails,
) -> tuple[Literal["add", "duplicate", "conflict"], tuple[str, int] | None]:
    expiry = None if details.expires_at is None else policy.timestamp(details.expires_at)
    row = reader.execute(
        """SELECT memory_id, revision,
                  (title=? AND content=? AND keywords=? AND applies_when=? AND expires_at IS ?) AS identical
           FROM memory_records
           WHERE scope_type=? AND scope_id=? AND kind='task_experience' AND status='active'
             AND title=? COLLATE NOCASE
           ORDER BY identical DESC, memory_id LIMIT 1""",
        (details.title, details.content, details.keywords, details.applies_when, expiry,
         scope.type, scope.id, details.title),
    ).fetchone()
    if row is None:
        return "add", None
    return ("duplicate" if row["identical"] else "conflict"), (row["memory_id"], row["revision"])


def finish(
    tx: SqliteUnitOfWork, candidate: MemoryCandidate, status: Literal["accepted", "revoked"],
    result: MemoryRecord | None,
) -> None:
    tx.execute(
        """UPDATE memory_candidates
           SET status=?, title=NULL, content=NULL, keywords=NULL, applies_when=NULL, expires_at=NULL,
               memory_id=?, memory_revision=?
           WHERE workspace_id=? AND id=? AND status='candidate'""",
        (status, None if result is None else result.memory_id, None if result is None else result.revision,
         candidate.scope.id, candidate.id),
    )


def proposal(reader: SqlReader, scope: MemoryScope, run_id: str, version: int) -> tuple[str, MemoryCandidate] | None:
    prior = reader.execute(
        _CANDIDATES + "WHERE c.workspace_id=? AND c.run_id=? AND c.policy_version=?",
        (scope.id, run_id, version),
    ).fetchone()
    return None if prior is None else (prior["proposal_sha256"], _published_candidate(prior))


def insert(
    tx: SqliteUnitOfWork, *, candidate_id: str, scope: MemoryScope, source: TerminalMemorySource,
    workspace_sha256: str, version: int, proposal_sha256: str, details: MemoryDetails,
    related: tuple[str, int] | None, review: str, now: str, source_paths: tuple[str, ...],
) -> MemoryCandidate:
    expires_at = None if details.expires_at is None else policy.timestamp(details.expires_at)
    row = tx.execute(
        """INSERT INTO memory_candidates (
               id, workspace_id, run_id, event_seq, event_version, run_status, validation_status,
               finished_at, result_message_id, result_version, result_sha256,
               event_sha256, workspace_sha256, policy_version, proposal_sha256,
               title, content, keywords, applies_when, expires_at, related_id, related_revision,
               review_kind, status, created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'candidate',?) RETURNING *""",
        (candidate_id, scope.id, source.run_id, source.event_seq, source.event_version,
         source.run_status, source.validation_status, source.finished_at, source.result_message_id,
         source.result_version, source.result_sha256, source.sha256,
         workspace_sha256, version, proposal_sha256, details.title, details.content,
         details.keywords, details.applies_when, expires_at, *(related or (None, None)),
         review, now),
    ).fetchone()
    if row is None:
        raise StorageError("Memory candidate write did not return its record")
    for ordinal, path in enumerate(source_paths):
        tx.execute("INSERT INTO memory_candidate_files VALUES (?, ?, ?)", (row["id"], ordinal, path))
    return _candidate(row, source_paths)


def list_pending(reader: SqlReader, scope: MemoryScope, limit: int) -> tuple[MemoryCandidate, ...]:
    rows = reader.execute(
        _CANDIDATES + "WHERE c.workspace_id=? AND c.status='candidate' ORDER BY c.created_at, c.id LIMIT ?",
        (scope.id, limit),
    ).fetchall()
    return tuple(_published_candidate(row) for row in rows)


def pending_paths(reader: SqlReader, scope: MemoryScope, candidate_id: str) -> tuple[str, ...] | None:
    row = reader.execute(
        _CANDIDATES + "WHERE c.workspace_id=? AND c.id=? AND c.status='candidate'",
        (scope.id, candidate_id),
    ).fetchone()
    return None if row is None else tuple(json.loads(row["source_paths"]))


def origin(reader: SqlReader, scope: MemoryScope, memory_id: str, revision: int) -> TerminalMemorySource | None:
    row = reader.execute(
        """SELECT c.* FROM memory_candidates c JOIN memory_records m
             ON m.scope_type='workspace' AND m.scope_id=c.workspace_id
             AND m.memory_id=c.memory_id AND m.revision=c.memory_revision
           WHERE c.workspace_id=? AND c.memory_id=? AND c.memory_revision=?""",
        (scope.id, memory_id, revision),
    ).fetchone()
    return None if row is None else _candidate(row).source


def get(tx: SqliteUnitOfWork, scope: MemoryScope, candidate_id: str) -> MemoryCandidate:
    row = tx.execute(
        _CANDIDATES + "WHERE c.workspace_id=? AND c.id=?", (scope.id, candidate_id),
    ).fetchone()
    if row is None:
        raise MemoryNotFound("Candidate is unavailable in this workspace")
    return _published_candidate(row)


class SqliteMemoryCandidateReader:
    def __init__(self, reader: SqlReader) -> None:
        self._reader = reader

    def terminal(self, scope: MemoryScope, run_id: str) -> TerminalMemorySource:
        return terminal(self._reader, scope.id, run_id)

    def proposal(self, scope: MemoryScope, run_id: str, version: int) -> tuple[str, MemoryCandidate] | None:
        return proposal(self._reader, scope, run_id, version)

    def list_pending(self, scope: MemoryScope, limit: int) -> tuple[MemoryCandidate, ...]:
        return list_pending(self._reader, scope, limit)

    def pending_paths(self, scope: MemoryScope, candidate_id: str) -> tuple[str, ...] | None:
        return pending_paths(self._reader, scope, candidate_id)

    def origin(self, scope: MemoryScope, memory_id: str, revision: int) -> TerminalMemorySource | None:
        return origin(self._reader, scope, memory_id, revision)

    def get(self, scope: MemoryScope, candidate_id: str) -> MemoryCandidate:
        return get(self._reader, scope, candidate_id)

    def related(self, scope: MemoryScope, details: MemoryDetails) -> tuple[str, tuple[str, int] | None]:
        return related(self._reader, scope, details)

    def require_current(self, scope: MemoryScope, version: WorkspaceVersion, sha256: str) -> None:
        if version.sha256 != sha256 or workspace_binding(self._reader, scope.id) != version.binding:
            raise MemoryConflict("Workspace version has changed")


class SqliteMemoryCandidateWriter(SqliteMemoryCandidateReader):
    def __init__(self, tx: SqliteUnitOfWork) -> None:
        super().__init__(tx)
        self._tx = tx

    def insert(
        self, *, candidate_id: str, scope: MemoryScope, source: TerminalMemorySource, workspace_sha256: str,
        version: int, proposal_sha256: str, details: MemoryDetails, related: tuple[str, int] | None,
        review: str, now: str, source_paths: tuple[str, ...],
    ) -> MemoryCandidate:
        return insert(
            self._tx, candidate_id=candidate_id, scope=scope, source=source, workspace_sha256=workspace_sha256,
            version=version, proposal_sha256=proposal_sha256, details=details, related=related, review=review,
            now=now, source_paths=source_paths,
        )

    def finish(
        self, candidate: MemoryCandidate, status: Literal["accepted", "revoked"], result: MemoryRecord | None,
    ) -> None:
        finish(self._tx, candidate, status, result)


class SqliteMemoryCandidateStore:
    """Provide candidate and record views over one SQLite transaction boundary."""

    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    @contextmanager
    def snapshot(self) -> Iterator[tuple[MemoryReader, MemoryCandidateReader]]:
        with self._database.snapshot() as reader:
            yield SqliteMemoryReader(reader), SqliteMemoryCandidateReader(reader)

    @contextmanager
    def transaction(self) -> Iterator[tuple[BusinessUnitOfWork, MemoryWriter, MemoryCandidateWriter]]:
        with self._database.transaction() as tx:
            yield tx, SqliteMemoryWriter(tx), SqliteMemoryCandidateWriter(tx)
