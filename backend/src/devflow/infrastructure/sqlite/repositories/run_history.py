"""Read Run source messages inside the creation or intent transaction."""

from dataclasses import dataclass
import json
import sqlite3
from typing import cast

from devflow.infrastructure.sqlite import SqliteUnitOfWork


_APPLIED_INPUT = (
    "FROM run_input_entries e JOIN runs r ON r.id=e.run_id "
    "JOIN sessions s ON s.id=r.session_id AND s.workspace_id=r.workspace_id "
    "JOIN run_inputs t ON t.run_id=r.id JOIN input_applications a ON a.run_id=r.id "
    "AND a.status='confirmed' AND e.input_seq BETWEEN a.from_seq AND a.to_seq "
    "WHERE e.status='applied' AND r.status IN ('succeeded','failed','cancelled') "
    "AND e.input_seq<=r.applied_input_seq AND a.context_revision<=r.context_revision "
)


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

    def applied_inputs(self, session_id: str, ids: tuple[str, ...]) -> dict[str, list[sqlite3.Row]]:
        rows = self.tx.execute(
            "SELECT e.id,e.run_id,e.message_id,e.kind,e.input_seq,e.question_id,e.question_revision,"
            "e.message_text,e.message_hash,e.based_input_seq,e.context_revision,r.applied_input_seq,"
            "r.context_revision AS run_revision,a.id AS application_id,a.context_revision AS application_revision,"
            "a.from_seq,a.to_seq,a.input_ids,a.input_ids_hash,t.trigger_message_id "
            + _APPLIED_INPUT + "AND r.session_id=? AND e.message_id IN (SELECT value FROM json_each(?))",
            (session_id, json.dumps(ids)),
        )
        result: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            result.setdefault(row["message_id"], []).append(row)
        return result

    def candidates(self, session_id: str, limit: int, *, include_applied: bool = False) -> list[sqlite3.Row]:
        extra = (
            " OR (m.role='user' AND m.source_input_entry_id IS NOT NULL AND EXISTS (SELECT 1 "
            + _APPLIED_INPUT + "AND e.id=m.source_input_entry_id AND e.message_id=m.id "
            "AND e.run_id=m.run_id AND r.session_id=m.session_id))"
        ) if include_applied else ""
        return self.tx.execute(
            "SELECT m.id,m.role,m.run_id,m.source_input_entry_id,"
            "COALESCE(length(CAST(m.content AS BLOB)),a.size) AS content_bytes "
            "FROM messages m "
            "LEFT JOIN artifacts a ON a.id=m.content_ref AND a.run_id=m.run_id WHERE m.session_id=? AND m.status='final' "
            "AND m.usage_class!='superseded' AND ((m.source_input_entry_id IS NULL AND ("
            "(m.role='user' AND (m.run_id IS NULL OR EXISTS (SELECT 1 FROM run_inputs i "
            "WHERE i.run_id=m.run_id AND i.trigger_message_id=m.id))) OR "
            "(m.role='assistant' AND m.usage_class='run_result' AND EXISTS (SELECT 1 FROM runs r "
            "WHERE r.id=m.run_id AND r.status IN ('succeeded','failed','cancelled') AND r.result_message_id=m.id))"
            "))" + extra + ") ORDER BY m.ordinal DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
