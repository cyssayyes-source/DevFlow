"""Transactional source version and context assembly storage."""

import sqlite3

from devflow.infrastructure.sqlite import SqliteUnitOfWork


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


def original_trigger(
    tx: SqliteUnitOfWork, run_id: str, session_id: str, workspace_id: str, message_id: str
) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT 1 FROM run_inputs i JOIN runs r ON r.id=i.run_id WHERE r.id=? AND r.session_id=? AND "
        "r.workspace_id=? AND i.trigger_message_id=?",
        (run_id, session_id, workspace_id, message_id),
    ).fetchone()
    return row


def selected_result(tx: SqliteUnitOfWork, run_id: str, message_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT source_version FROM run_source_messages WHERE run_id=? AND source_message_id=?",
        (run_id, message_id),
    ).fetchone()
    return row


def result_origin(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT id,status,result_message_id,session_id,workspace_id FROM runs WHERE id=?",
        (run_id,),
    ).fetchone()
    return row


def source_head(tx: SqliteUnitOfWork, run_id: str, source_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM context_source_versions WHERE run_id=? AND source_id=? ORDER BY validity_version DESC LIMIT 1",
        (run_id, source_id),
    ).fetchone()
    return row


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
