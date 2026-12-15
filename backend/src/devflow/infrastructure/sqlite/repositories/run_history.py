"""Read Run source messages inside the creation or intent transaction."""

from dataclasses import dataclass
import sqlite3
from typing import cast

from devflow.infrastructure.sqlite import SqliteUnitOfWork


@dataclass(frozen=True, slots=True)
class SqliteHistoryReader:
    tx: SqliteUnitOfWork

    def message(self, session_id: str, message_id: str) -> sqlite3.Row | None:
        return cast(
            sqlite3.Row | None,
            self.tx.execute("SELECT * FROM messages WHERE id=? AND session_id=?", (message_id, session_id)).fetchone(),
        )

    def run(self, run_id: str) -> sqlite3.Row | None:
        return cast(sqlite3.Row | None, self.tx.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())

    def is_trigger(self, run_id: str, message_id: str) -> bool:
        return (
            self.tx.execute(
                "SELECT 1 FROM run_inputs WHERE run_id=? AND trigger_message_id=?", (run_id, message_id)
            ).fetchone()
            is not None
        )

    def artifact(self, artifact_id: str, run_id: str) -> sqlite3.Row | None:
        return cast(
            sqlite3.Row | None,
            self.tx.execute("SELECT * FROM artifacts WHERE id=? AND run_id=?", (artifact_id, run_id)).fetchone(),
        )

    def candidates(self, session_id: str, limit: int) -> list[sqlite3.Row]:
        return self.tx.execute(
            "SELECT m.id,m.role,COALESCE(length(CAST(m.content AS BLOB)),a.size) AS content_bytes "
            "FROM messages m "
            "LEFT JOIN artifacts a ON a.id=m.content_ref AND a.run_id=m.run_id WHERE m.session_id=? AND m.status='final' "
            "AND m.usage_class!='superseded' AND m.source_input_entry_id IS NULL AND ("
            "(m.role='user' AND (m.run_id IS NULL OR EXISTS (SELECT 1 FROM run_inputs i "
            "WHERE i.run_id=m.run_id AND i.trigger_message_id=m.id))) OR "
            "(m.role='assistant' AND m.usage_class='run_result' AND EXISTS (SELECT 1 FROM runs r "
            "WHERE r.id=m.run_id AND r.status IN ('succeeded','failed','cancelled') AND r.result_message_id=m.id))"
            ") ORDER BY m.ordinal DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
