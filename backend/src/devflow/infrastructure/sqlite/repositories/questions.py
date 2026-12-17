"""Persistence queries and transitions for durable Run question waits."""

import sqlite3
from devflow.infrastructure.sqlite import SqliteUnitOfWork


def candidate_decision(reader: sqlite3.Connection | SqliteUnitOfWork, run_id: str, step_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT decision FROM role_candidates WHERE model_step_id=? AND run_id=?", (step_id, run_id)
    ).fetchone()
    return row


def proposal(reader: sqlite3.Connection | SqliteUnitOfWork, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute(
        "SELECT * FROM question_proposals WHERE request_id=?", (request_id,)
    ).fetchone()
    return row


def insert_proposal(tx: SqliteUnitOfWork, request_id: str, run_id: str, epoch: int, question_key: str,
                    proposal_ref: str, request: str, question: str, binding_hash: str, now: str) -> None:
    tx.execute(
        "INSERT INTO question_proposals VALUES (?,?,?,?,?,?,?,?,?)",
        (request_id, run_id, epoch, question_key, proposal_ref, request, question, binding_hash, now),
    )


def insert_candidate_source(tx: SqliteUnitOfWork, request_id: str, step_id: str, decision: str) -> None:
    tx.execute("INSERT INTO question_candidate_sources VALUES (?,?,?)", (request_id, step_id, decision))


def wait(tx: SqliteUnitOfWork, wait_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT q.*,p.question,p.request,p.binding_hash FROM questions q "
        "JOIN question_proposals p USING(request_id) WHERE q.id=?", (wait_id,)
    ).fetchone()
    return row


def candidate_source(tx: SqliteUnitOfWork, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT decision FROM question_candidate_sources WHERE request_id=?", (request_id,)
    ).fetchone()
    return row


def proposal_for_execution(tx: SqliteUnitOfWork, request_id: str, run_id: str, epoch: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM question_proposals WHERE request_id=? AND run_id=? AND execution_epoch=?",
        (request_id, run_id, epoch),
    ).fetchone()
    return row


def wait_for_request(tx: SqliteUnitOfWork, request_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT id,revision FROM questions WHERE request_id=?", (request_id,)
    ).fetchone()
    return row


def next_revision(tx: SqliteUnitOfWork, run_id: str, question_key: str) -> int:
    row = tx.execute(
        "SELECT coalesce(max(revision),0)+1 FROM questions WHERE run_id=? AND question_key=?",
        (run_id, question_key),
    ).fetchone()
    return int(row[0])


def insert_wait(tx: SqliteUnitOfWork, wait_id: str, request_id: str, run_id: str, epoch: int,
                question_key: str, revision: int, now: str) -> None:
    tx.execute(
        "INSERT INTO questions (id,request_id,run_id,execution_epoch,question_key,revision,status,created_at) "
        "VALUES (?,?,?,?,?,?,'preparing',?)",
        (wait_id, request_id, run_id, epoch, question_key, revision, now),
    )


def set_blocking_question(tx: SqliteUnitOfWork, wait_id: str, run_id: str) -> None:
    tx.execute("UPDATE runs SET blocking_question_id=?,version=version+1 WHERE id=?", (wait_id, run_id))


def input_run(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.*,c.config_snapshot,c.graph_version,c.state_schema_version FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (run_id,)
    ).fetchone()
    return row


def mark_run_running(tx: SqliteUnitOfWork, run_id: str) -> None:
    tx.execute("UPDATE runs SET status='running',version=version+1 WHERE id=?", (run_id,))


def invalidate_wait(tx: SqliteUnitOfWork, wait_id: str, status: str, reason: str) -> None:
    tx.execute(
        "UPDATE questions SET status=?,invalidation_reason=?,version=version+1 WHERE id=?",
        (status, reason, wait_id),
    )


def increment_run_version(tx: SqliteUnitOfWork, run_id: str) -> None:
    tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (run_id,))


def request_stop(tx: SqliteUnitOfWork, run_id: str, reason: str) -> None:
    tx.execute("UPDATE runs SET stop_reason=coalesce(stop_reason,?),version=version+1 WHERE id=?", (reason, run_id))


def publish_wait(tx: SqliteUnitOfWork, run_id: str, wait_id: str) -> None:
    tx.execute("UPDATE questions SET status='pending',version=version+1 WHERE id=?", (wait_id,))
    tx.execute("UPDATE runs SET status='waiting_input',version=version+1 WHERE id=?", (run_id,))


def answer_wait(tx: SqliteUnitOfWork, wait_id: str, status: str, input_id: str) -> None:
    tx.execute(
        "UPDATE questions SET status=?,answer_input_id=?,version=version+1 WHERE id=?",
        (status, input_id, wait_id),
    )
