"""Transactional model, tool group, and source evidence for replay."""

import sqlite3

from devflow.infrastructure.sqlite import SqliteUnitOfWork


def candidate_metadata(
    tx: SqliteUnitOfWork, run_id: str, epoch: int, inline_limit: int,
) -> list[sqlite3.Row]:
    """Include newly settled steps before replay registration, in adoption order.

    Read only ledger metadata. Group results contain references, never the data
    artifacts themselves. The first invocation is used only for single-call reads.
    """
    return tx.execute(
        """
        SELECT s.id, s.response_ref, q.plan_step_id, g.group_ref, t.evidence_ref,
               response.size AS response_size, COALESCE(evidence.size, 0) AS evidence_size,
               COUNT(c.key) AS call_count,
               SUM(MIN(?, COALESCE(json_extract(c.value, '$.value.result.data_ref.size_bytes'), 0))) AS data_size,
               MAX(CASE WHEN c.key IS NULL THEN 0
                        WHEN json_extract(c.value, '$.value.kind') = 'result'
                         AND json_extract(c.value, '$.value.status') = 'succeeded'
                         AND json_extract(c.value, '$.value.adopted') = 1
                         AND json_extract(c.value, '$.value.result.kind') = 'completed' THEN 0
                        ELSE 1 END) AS failed,
               json_extract(m.document, '$.invocation.tool.tool_id') AS tool_id,
               json_extract(m.document, '$.invocation.arguments.path') AS path,
               json_extract(m.document, '$.invocation.arguments.start_line') AS start_line,
               json_extract(m.document, '$.invocation.arguments.max_lines') AS max_lines,
               json_extract(t.document, '$.calls[0].value.result.data_ref.sha256') AS data_hash,
               json_extract(t.document, '$.calls[0].value.result.truncated') AS truncated
        FROM model_steps s JOIN model_attempts a ON a.id = s.accepted_attempt_id
        LEFT JOIN agent_role_requests q ON q.id = s.id AND q.run_id = s.run_id
        LEFT JOIN artifacts response ON response.id = s.response_ref AND response.run_id = s.run_id
        LEFT JOIN role_tool_groups g ON g.model_step_id = s.id AND g.run_id = s.run_id
        LEFT JOIN role_tool_mappings m ON m.group_ref = g.group_ref AND m.ordinal = 0
        LEFT JOIN tool_group_results t ON t.group_ref = g.group_ref AND t.run_id = s.run_id
        LEFT JOIN artifacts evidence ON evidence.id = t.evidence_ref AND evidence.run_id = s.run_id
        LEFT JOIN json_each(t.document, '$.calls') c
        WHERE s.run_id = ? AND a.execution_epoch = ? AND s.role <> 'compactor'
        GROUP BY s.id ORDER BY a.rowid
        """,
        (inline_limit, run_id, epoch),
    ).fetchall()


def accepted_attempt(tx: SqliteUnitOfWork, step_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT s.*,a.request AS attempt_request,a.result AS attempt_result,"
        "a.attempt_no AS attempt_no,a.request_id AS attempt_request_id,"
        "a.status AS attempt_status,a.response_ref AS attempt_response,a.execution_epoch AS attempt_epoch,"
        "a.worker_id AS attempt_worker,a.local_finished_at,r.id AS retirement_id,r.execution_epoch AS retirement_epoch,"
        "r.worker_id AS retirement_worker,r.request_task_done,r.provider_closed FROM model_steps s "
        "JOIN model_attempts a ON a.id=s.accepted_attempt_id "
        "LEFT JOIN model_retirements r ON r.id=a.local_retirement_ref AND r.attempt_id=a.id "
        "WHERE s.id=? AND s.run_id=?",
        (step_id, run_id),
    ).fetchone()
    return row


def tool_group(tx: SqliteUnitOfWork, step_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM role_tool_groups WHERE model_step_id=? AND run_id=?",
        (step_id, run_id),
    ).fetchone()
    return row


def mappings(tx: SqliteUnitOfWork, group_ref: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT * FROM role_tool_mappings WHERE group_ref=? ORDER BY ordinal",
        (group_ref,),
    ).fetchall()


def group_result(tx: SqliteUnitOfWork, group_ref: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM tool_group_results WHERE group_ref=? AND run_id=?",
        (group_ref, run_id),
    ).fetchone()
    return row


def closure(tx: SqliteUnitOfWork, call_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM tool_group_closures WHERE call_id=?",
        (call_id,),
    ).fetchone()
    return row


def physical_result(tx: SqliteUnitOfWork, call_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT status,result,adopted,request,reservation_id FROM tool_calls WHERE id=? AND run_id=?",
        (call_id, run_id),
    ).fetchone()
    return row


def validation_request(tx: SqliteUnitOfWork, call_id: str, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT v.document,v.request_ref,v.request_hash FROM validation_requests v JOIN artifacts a ON "
        "a.id=v.request_ref AND a.run_id=v.run_id AND a.kind='validation_request' WHERE v.call_id=? AND v.run_id=?",
        (call_id, run_id),
    ).fetchone()
    return row


def response_for_step(tx: SqliteUnitOfWork, run_id: str, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT response_ref FROM model_replay_sources WHERE run_id=? AND model_step_id=?",
        (run_id, step_id),
    ).fetchone()
    return row


def registered_step(tx: SqliteUnitOfWork, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT document,binding_hash FROM model_replay_sources WHERE model_step_id=?",
        (step_id,),
    ).fetchone()
    return row


def registered_response(tx: SqliteUnitOfWork, response_ref: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT document FROM model_replay_sources WHERE response_ref=?",
        (response_ref,),
    ).fetchone()
    return row


def insert(
    tx: SqliteUnitOfWork,
    response_ref: str,
    run_id: str,
    step_id: str,
    attempt_id: str,
    group_ref: str | None,
    result_ref: str | None,
    document: str,
    binding_hash: str,
    registered_at: str,
) -> None:
    tx.execute(
        "INSERT INTO model_replay_sources VALUES (?,?,?,?,?,?,?,?,?)",
        (response_ref, run_id, step_id, attempt_id, group_ref, result_ref, document, binding_hash, registered_at),
    )


def find(tx: SqliteUnitOfWork, run_id: str, source_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM model_replay_sources WHERE run_id=? AND (response_ref=? OR result_ref=?)",
        (run_id, source_id, source_id),
    ).fetchone()
    return row


def references_for_run(tx: SqliteUnitOfWork, run_id: str) -> list[sqlite3.Row]:
    return tx.execute(
        "SELECT response_ref,result_ref FROM model_replay_sources WHERE run_id=?",
        (run_id,),
    ).fetchall()
