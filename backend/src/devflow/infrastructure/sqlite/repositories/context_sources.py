"""Transactional source version and context assembly storage."""

from dataclasses import dataclass, replace
import json
import sqlite3
from typing import Any

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories.run_history import SqliteHistoryReader


def active_run(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.*,c.config_snapshot,c.config_hash,c.graph_version,c.state_schema_version FROM runs r JOIN "
        "run_configurations c ON c.run_id=r.id JOIN sessions s ON s.id=r.session_id AND "
        "s.workspace_id=r.workspace_id WHERE r.id=? AND s.archived_at IS NULL",
        (run_id,),
    ).fetchone()
    return row


def classified_artifact(tx: SqliteUnitOfWork, artifact_id: str, run_id: str, classification: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM artifacts WHERE id=? AND run_id=? AND classification=?",
        (artifact_id, run_id, classification),
    ).fetchone()
    return row


def history_selection(tx: SqliteUnitOfWork, run_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT ordinal,source_message_id,source_version FROM run_source_messages WHERE run_id=? ORDER BY ordinal",
        (run_id,),
    ).fetchall()


def session_message(tx: SqliteUnitOfWork, message_id: str, session_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM messages WHERE id=? AND session_id=?",
        (message_id, session_id),
    ).fetchone()
    return row


@dataclass(frozen=True, slots=True)
class HistoryMessage:
    message: dict[str, Any]
    source_version: int | None
    trigger_message_id: str | None
    origin: dict[str, Any] | None
    applied: tuple[sqlite3.Row, ...] = ()


def history_messages(
    tx: SqliteUnitOfWork, run_id: str, session_id: str, message_ids: tuple[str, ...]
) -> dict[str, HistoryMessage]:
    """Keep missing selections and origins distinguishable from missing messages."""
    rows = tx.execute(
        "SELECT m.*,s.source_version AS selected_version,i.trigger_message_id AS original_trigger_id,"
        "r.id AS origin_id,r.status AS origin_status,r.result_message_id AS origin_result_message_id,"
        "r.session_id AS origin_session_id,r.workspace_id AS origin_workspace_id "
        "FROM messages m LEFT JOIN run_source_messages s ON s.run_id=? AND s.source_message_id=m.id "
        "LEFT JOIN runs r ON r.id=m.run_id LEFT JOIN run_inputs i ON i.run_id=r.id "
        "WHERE m.session_id=? AND m.id IN (SELECT value FROM json_each(?))",
        (run_id, session_id, json.dumps(message_ids)),
    )
    result = {}
    for row in rows:
        message = dict(row)
        version = message.pop("selected_version")
        trigger = message.pop("original_trigger_id")
        origin = {key: message.pop("origin_" + key)
                  for key in ("id", "status", "result_message_id", "session_id", "workspace_id")}
        result[message["id"]] = HistoryMessage(message, version, trigger, origin if origin["id"] is not None else None)
    supplements = tuple(key for key, item in result.items() if item.message["source_input_entry_id"] is not None)
    if supplements:
        for key, applications in SqliteHistoryReader(tx).applied_inputs(session_id, supplements).items():
            result[key] = replace(result[key], applied=tuple(applications))
    return result


def applied_input_entry(tx: SqliteUnitOfWork, entry_id: str | None, run_id: str, message_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM run_input_entries WHERE id=? AND run_id=? AND message_id=?",
        (entry_id, run_id, message_id),
    ).fetchone()
    return row


def confirmed_applications(tx: SqliteUnitOfWork, run_id: str, input_seq: int) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT id,execution_epoch,from_seq,to_seq,context_revision,input_ids,input_ids_hash FROM "
        "input_applications WHERE run_id=? AND status='confirmed' AND ? BETWEEN from_seq AND to_seq",
        (run_id, input_seq),
    ).fetchall()


def source_head(tx: SqliteUnitOfWork, run_id: str, source_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM context_source_versions WHERE run_id=? AND source_id=? ORDER BY validity_version DESC LIMIT 1",
        (run_id, source_id),
    ).fetchone()
    return row


def source_heads(tx: SqliteUnitOfWork, run_id: str, source_ids: tuple[str, ...]) -> dict[str, sqlite3.Row]:
    """Use the version index for each requested ID, including inactive heads."""
    if not source_ids:
        return {}
    if len(source_ids) == 1:
        head = source_head(tx, run_id, source_ids[0])
        return {} if head is None else {source_ids[0]: head}
    rows = tx.execute(
        "SELECT v.* FROM json_each(?) ids JOIN context_source_versions v ON v.rowid=("
        "SELECT rowid FROM context_source_versions WHERE run_id=? AND source_id=ids.value "
        "ORDER BY validity_version DESC LIMIT 1)",
        (json.dumps(source_ids), run_id),
    )
    return {row["source_id"]: row for row in rows}


def insert_source(
    tx: SqliteUnitOfWork,
    run_id: str,
    source_id: str,
    kind: str,
    session_id: str,
    workspace_id: str,
    version: int,
    content_hash: str,
    expires_at: str | None,
    facts: str,
    created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO context_source_versions VALUES(?,?,1,?,?,?,?,?,'active',?,?,?,?,?)",
        (
            run_id,
            source_id,
            kind,
            session_id,
            workspace_id,
            version,
            content_hash,
            expires_at,
            facts,
            "source_acquired",
            "runtime",
            created_at,
        ),
    )


def append_invalidation(
    tx: SqliteUnitOfWork,
    run_id: str,
    source_id: str,
    validity_version: int,
    current: sqlite3.Row,
    status: str,
    reason: str,
    actor: str,
    created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO context_source_versions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            run_id,
            source_id,
            validity_version,
            current["kind"],
            current["session_id"],
            current["workspace_id"],
            current["source_version"],
            current["content_hash"],
            status,
            current["expires_at"],
            current["facts"],
            reason,
            actor,
            created_at,
        ),
    )


def existing_assembly(tx: SqliteUnitOfWork, assembly_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM context_assemblies WHERE assembly_id=?",
        (assembly_id,),
    ).fetchone()
    return row


def insert_assembly(
    tx: SqliteUnitOfWork,
    assembly_id: str,
    run_id: str,
    identity: str,
    context: str,
    guard: str,
    manifest: str,
    references: tuple[str, ...],
    input_hash: str,
    manifest_hash: str,
    assembly_hash: str,
    exposure_hash: str,
    created_at: str,
) -> None:
    tx.execute(
        "INSERT INTO context_assemblies VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            assembly_id,
            run_id,
            identity,
            context,
            guard,
            manifest,
            *references,
            input_hash,
            manifest_hash,
            assembly_hash,
            exposure_hash,
            created_at,
        ),
    )


def assembly(tx: SqliteUnitOfWork, assembly_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM context_assemblies WHERE assembly_id=? AND run_id=?",
        (assembly_id, run_id),
    ).fetchone()
    return row
