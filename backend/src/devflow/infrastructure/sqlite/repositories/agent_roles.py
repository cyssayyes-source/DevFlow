"""Role configuration, graph origin and input evidence for Agent requests."""

import sqlite3
from devflow.infrastructure.sqlite import SqliteUnitOfWork


def configured_roles(connection: sqlite3.Connection, run_id: str) -> set[str]:
    return {
        row["role"]
        for row in connection.execute("SELECT role FROM agent_role_configurations WHERE run_id=?", (run_id,))
    }


def configure(
    tx: SqliteUnitOfWork, run_id: str, role: str, values: tuple[str, str, str, str, str], instruction_ref: str, now: str
) -> None:
    tx.execute(
        "INSERT INTO agent_role_configurations VALUES (?,?,?,?,?,?,?,?,?)",
        (run_id, role, *values[:2], instruction_ref, *values[2:], now),
    )


def insert_request(
    tx: SqliteUnitOfWork,
    request_id: str,
    run_id: str,
    role: str,
    identity: str,
    origin: str,
    trigger_ref: str,
    step_id: str | None,
    input_seq: int,
    revision: int,
    now: str,
) -> None:
    tx.execute(
        "INSERT INTO agent_role_requests VALUES (?,?,?,?,?,?,?,?,?,?)",
        (request_id, run_id, role, identity, origin, trigger_ref, step_id, input_seq, revision, now),
    )


def has_purpose(tx: SqliteUnitOfWork, run_id: str, trigger_ref: str) -> bool:
    return (
        tx.execute(
            "SELECT 1 FROM run_inputs WHERE run_id=?1 AND trigger_message_id=?2 UNION ALL "
            "SELECT 1 FROM model_steps WHERE run_id=?1 AND response_ref=?2 UNION ALL "
            "SELECT 1 FROM agent_plans WHERE run_id=?1 AND proposal_ref=?2 UNION ALL "
            "SELECT 1 FROM agent_replans WHERE run_id=?1 AND reason_ref=?2 UNION ALL "
            "SELECT 1 FROM agent_step_acceptances WHERE run_id=?1 AND id=?2 UNION ALL "
            "SELECT 1 FROM tool_group_results WHERE run_id=?1 AND evidence_ref=?2 LIMIT 1",
            (run_id, trigger_ref),
        ).fetchone()
        is not None
    )


def has_logical_step(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> bool:
    return (
        tx.execute(
            "SELECT 1 FROM command_receipts WHERE scope=? AND idempotency_key=? "
            "UNION ALL SELECT 1 FROM model_steps WHERE run_id=? AND request_id=? LIMIT 1",
            ("logical_step:" + run_id, request_id, run_id, request_id),
        ).fetchone()
        is not None
    )


def configuration(tx: SqliteUnitOfWork, run_id: str, role: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = tx.execute(
        "SELECT * FROM agent_role_configurations WHERE run_id=? AND role=?", (run_id, role)
    ).fetchone()
    return result


def dispatches(
    tx: SqliteUnitOfWork,
    run_id: str,
) -> list[sqlite3.Row]:
    result: list[sqlite3.Row] = tx.execute(
        "SELECT role,dispatch_spec FROM agent_role_configurations WHERE run_id=?", (run_id,)
    ).fetchall()
    return result


def exposures(
    tx: SqliteUnitOfWork,
    run_id: str,
) -> list[sqlite3.Row]:
    result: list[sqlite3.Row] = tx.execute(
        "SELECT exposure_id,profile,exposure FROM context_tool_exposures WHERE run_id=? ORDER BY rowid", (run_id,)
    ).fetchall()
    return result


def reserved(tx: SqliteUnitOfWork, run_id: str, epoch: int, worker_id: str) -> list[sqlite3.Row]:
    result: list[sqlite3.Row] = tx.execute(
        "SELECT operation,request FROM graph_segments WHERE run_id=? AND execution_epoch=? AND "
        "worker_id=? AND status='reserved'",
        (run_id, epoch, worker_id),
    ).fetchall()
    return result


def by_origin(tx: SqliteUnitOfWork, run_id: str, origin: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = tx.execute(
        "SELECT * FROM agent_role_requests WHERE run_id=? AND origin=?", (run_id, origin)
    ).fetchone()
    return result


def model_request(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> sqlite3.Row | None:
    result: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_steps WHERE run_id=? AND request_id=?", (run_id, request_id)
    ).fetchone()
    return result


def trigger(
    tx: SqliteUnitOfWork,
    run_id: str,
) -> sqlite3.Row | None:
    result: sqlite3.Row | None = tx.execute(
        "SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (run_id,)
    ).fetchone()
    return result


def applied_inputs(tx: SqliteUnitOfWork, run_id: str, through: int) -> list[sqlite3.Row]:
    result: list[sqlite3.Row] = tx.execute(
        "SELECT message_id FROM run_input_entries WHERE run_id=? AND status='applied' AND input_seq<=? "
        "ORDER BY input_seq",
        (run_id, through),
    ).fetchall()
    return result


def history(
    tx: SqliteUnitOfWork,
    run_id: str,
) -> list[sqlite3.Row]:
    result: list[sqlite3.Row] = tx.execute(
        "SELECT s.source_message_id,m.role FROM run_source_messages s JOIN messages m ON "
        "m.id=s.source_message_id WHERE s.run_id=? ORDER BY s.ordinal",
        (run_id,),
    ).fetchall()
    return result


def history_catalog(tx: SqliteUnitOfWork, run_id: str, session_id: str) -> list[sqlite3.Row]:
    """Keep ranking hints local and bounded, even for artifact-backed results."""
    result: list[sqlite3.Row] = tx.execute(
        "SELECT s.ordinal,s.source_message_id,s.source_version,m.role,m.run_id AS origin_run_id,"
        "r.status AS origin_status,r.validation_status,m.source_input_entry_id,"
        "COALESCE(length(CAST(m.content AS BLOB)),a.size) AS content_bytes,"
        "CASE WHEN m.role='user' THEN substr(m.content,1,512) END AS hint,"
        "CASE WHEN m.content IS NOT NULL THEN length(json_quote(m.content)) ELSE a.size END AS quoted_size "
        "FROM run_source_messages s LEFT JOIN messages m ON m.id=s.source_message_id "
        "AND m.version=s.source_version AND m.session_id=? AND m.status='final' AND m.usage_class!='superseded' "
        "LEFT JOIN runs r ON r.id=m.run_id AND r.session_id=m.session_id "
        "LEFT JOIN artifacts a ON a.id=m.content_ref AND a.run_id=m.run_id "
        "WHERE s.run_id=? ORDER BY s.ordinal", (session_id, run_id),
    ).fetchall()
    return result


def adopted_steps(tx: SqliteUnitOfWork, run_id: str, epoch: int) -> list[sqlite3.Row]:
    result: list[sqlite3.Row] = tx.execute(
        "SELECT s.id FROM model_steps s JOIN model_attempts a ON a.id=s.accepted_attempt_id WHERE "
        "s.run_id=? AND a.execution_epoch=? AND s.role<>'compactor' ORDER BY a.rowid",
        (run_id, epoch),
    ).fetchall()
    return result


def source_versions(
    tx: SqliteUnitOfWork,
    run_id: str,
) -> list[sqlite3.Row]:
    result: list[sqlite3.Row] = tx.execute(
        "SELECT v.source_id,v.validity_version,v.status,v.content_hash FROM context_source_versions v "
        "LEFT JOIN artifacts a ON a.id=v.source_id WHERE v.run_id=? AND (a.kind IS NULL OR "
        "a.kind<>'agent_context_snapshot') ORDER BY v.source_id,v.validity_version",
        (run_id,),
    ).fetchall()
    return result


def role_request(tx: SqliteUnitOfWork, run_id: str, request_id: str) -> sqlite3.Row | None:
    role: sqlite3.Row | None = tx.execute(
        "SELECT * FROM agent_role_requests WHERE run_id=? AND id=?", (run_id, request_id)
    ).fetchone()
    return role
