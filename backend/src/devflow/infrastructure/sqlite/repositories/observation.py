"""SQL for Run observation. All reads use the caller's original read snapshot."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
import sqlite3
from typing import Any, cast

from devflow.application.common.errors import QueryError
from devflow.application.runs.ports import RunRow
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.repositories.messages import document


class SqliteObservationStore:
    def __init__(self, database: SqliteDatabase) -> None:
        self._database = database

    @contextmanager
    def snapshot(self, expired: Callable[[], bool] | None = None) -> Iterator[sqlite3.Connection]:
        with self._database.snapshot() as connection:
            if expired is None:
                yield connection
                return

            interrupted = False

            def progress() -> int:
                nonlocal interrupted
                interrupted = expired()
                return int(interrupted)

            connection.set_progress_handler(progress, 1000)
            try:
                yield connection
            except sqlite3.DatabaseError as exc:
                if interrupted and getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT:
                    raise QueryError("ARTIFACT_QUERY_TIMEOUT") from exc
                raise
            finally:
                connection.set_progress_handler(None, 0)

    def run(self, connection: sqlite3.Connection, run_id: str) -> RunRow | None:
        cursor = connection.execute(
            "SELECT r.*,c.config_snapshot,c.config_hash FROM runs r JOIN run_configurations c ON c.run_id=r.id "
            "WHERE r.id=?",
            (run_id,),
        )
        return cast(sqlite3.Row | None, cursor.fetchone())

    def artifacts(self, connection: sqlite3.Connection, run_id: str) -> Iterable[RunRow]:
        cursor = connection.execute(
            "SELECT a.rowid AS ordinal,a.*,s.id AS source_id,s.run_id AS source_run_id,s.kind AS "
            "source_kind,s.content_hash AS source_content_hash,s.size AS source_size,s.created_at AS "
            "source_created_at,s.classification AS source_classification,s.source_artifact_id AS "
            "source_source_artifact_id,s.projection_rule_version AS source_projection_rule_version,EXISTS(SELECT "
            "1 FROM catalog_artifacts c WHERE c.id=a.id) AS projection_is_catalog,EXISTS(SELECT 1 FROM "
            "catalog_artifacts c WHERE c.id=s.id) AS source_is_catalog FROM artifacts a LEFT JOIN artifacts s ON "
            "s.id=a.source_artifact_id WHERE a.run_id=? AND a.classification='redacted_projection' ORDER BY "
            "a.rowid",
            (run_id,),
        )
        return cursor

    def inputs(self, connection: sqlite3.Connection, run_id: str, after: int, count: int) -> Iterable[RunRow]:
        cursor = connection.execute(
            "SELECT * FROM run_input_entries WHERE run_id=? AND input_seq>? ORDER BY input_seq LIMIT ?",
            (run_id, after, count),
        )
        return cursor

    def approval(self, connection: sqlite3.Connection, approval_id: str, run_id: str) -> RunRow | None:
        cursor = connection.execute(
            "SELECT a.*,p.request,p.binding_hash,p.expires_at,p.review FROM approvals a JOIN human_proposals p "
            "USING(request_id) WHERE a.id=? AND a.run_id=?",
            (approval_id, run_id),
        )
        return cast(sqlite3.Row | None, cursor.fetchone())

    def question(self, connection: sqlite3.Connection, question_id: str, run_id: str) -> RunRow | None:
        cursor = connection.execute(
            "SELECT q.*,p.question FROM questions q JOIN question_proposals p USING(request_id) WHERE q.id=? AND "
            "q.run_id=?",
            (question_id, run_id),
        )
        return cast(sqlite3.Row | None, cursor.fetchone())

    def tools(self, connection: sqlite3.Connection, run_id: str, after: int, count: int) -> Sequence[RunRow]:
        cursor = connection.execute(
            "SELECT rowid AS ordinal,* FROM tool_calls WHERE run_id=? AND rowid>? ORDER BY rowid LIMIT ?",
            (run_id, after, count),
        )
        return cursor.fetchall()

    def changes(self, connection: sqlite3.Connection, run_id: str, after: int, count: int) -> Sequence[RunRow]:
        cursor = connection.execute(
            "SELECT s.rowid AS ordinal,s.id AS change_set_id,s.call_id,s.status,(SELECT count(*) FROM "
            "file_changes f WHERE f.change_set_id=s.id) AS file_count FROM change_sets s WHERE s.run_id=? AND "
            "s.rowid>? ORDER BY s.rowid LIMIT ?",
            (run_id, after, count),
        )
        return cursor.fetchall()

    def run_messages(self, connection: sqlite3.Connection, run_id: str, count: int) -> Iterable[dict[str, Any]]:
        cursor = connection.execute(
            "SELECT * FROM messages WHERE run_id=? ORDER BY ordinal LIMIT ?",
            (run_id, count),
        )
        return (document(row) for row in cursor)

    def session_exists(self, connection: sqlite3.Connection, session_id: str) -> bool:
        cursor = connection.execute(
            "SELECT 1 FROM sessions WHERE id=?",
            (session_id,),
        )
        return cursor.fetchone() is not None

    def message_anchor(self, connection: sqlite3.Connection, session_id: str, message_id: str) -> RunRow | None:
        cursor = connection.execute(
            "SELECT ordinal FROM messages WHERE session_id=? AND id=?",
            (session_id, message_id),
        )
        return cast(sqlite3.Row | None, cursor.fetchone())

    def session_messages(
        self, connection: sqlite3.Connection, session_id: str, after: int, count: int
    ) -> Iterable[dict[str, Any]]:
        cursor = connection.execute(
            "SELECT * FROM messages WHERE session_id=? AND ordinal>? ORDER BY ordinal LIMIT ?",
            (session_id, after, count),
        )
        return (document(row) for row in cursor)

    def oldest_event(self, connection: sqlite3.Connection, run_id: str) -> int | None:
        cursor = connection.execute(
            "SELECT min(seq) FROM run_events WHERE run_id=?",
            (run_id,),
        )
        return cast(int | None, cursor.fetchone()[0])

    def events(self, connection: sqlite3.Connection, run_id: str, after: int, count: int) -> Sequence[RunRow]:
        cursor = connection.execute(
            "SELECT * FROM run_events WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?",
            (run_id, after, count),
        )
        return cursor.fetchall()
