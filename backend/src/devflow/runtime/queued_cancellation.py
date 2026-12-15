"""Atomic cancellation of a queued Run which has never owned execution."""

from __future__ import annotations

import hashlib
import sqlite3
from typing import Any
from uuid import uuid4

from devflow.infrastructure.sqlite.repositories.messages import MessageRepository
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.application.common.errors import AdmissionDenied
from devflow.infrastructure.sqlite.repositories.events import append_run_event


def never_started_in(tx: SqliteUnitOfWork, row: sqlite3.Row) -> bool:
    if (row["status"] != "queued" or row["execution_epoch"] != 0 or row["worker_id"] is not None
            or row["started_at"] is not None or row["result_message_id"] is not None
            or row["applied_input_seq"] != 0 or row["blocking_approval_id"] is not None
            or row["blocking_question_id"] is not None):
        return False
    for table in ("workspace_claims", "run_backend_owners", "graph_segments", "model_steps", "model_attempts",
                  "tool_calls", "approvals", "questions", "input_applications", "active_time_intervals"):
        if tx.execute(f"SELECT 1 FROM {table} WHERE run_id=? LIMIT 1", (row["id"],)).fetchone():
            return False
    return tx.execute("SELECT 1 FROM run_input_entries WHERE run_id=? AND status<>'received' LIMIT 1",
                      (row["id"],)).fetchone() is None


def cancel_never_started_in(tx: SqliteUnitOfWork, row: sqlite3.Row, *, now: str,
                            messages: MessageRepository) -> dict[str, Any]:
    if not never_started_in(tx, row):
        raise AdmissionDenied("CANCELLATION_EXECUTION_HISTORY_PRESENT")
    run_id = row["id"]
    tx.execute("UPDATE runs SET status='cancelled',cancel_requested_at=coalesce(cancel_requested_at,?),"
               "finished_at=?,version=version+1 WHERE id=?", (now, now, run_id))
    append_run_event(tx, run_id, "run.status_changed", {"from": "queued", "to": "cancelled"}, now)
    inputs = tx.execute("SELECT id,input_seq FROM run_input_entries WHERE run_id=? AND status='received' ORDER BY input_seq",
                        (run_id,)).fetchall()
    for entry in inputs:
        reason = "RUN_CANCELLED_BEFORE_START"
        tx.execute("UPDATE run_input_entries SET status='not_applied',not_applied_reason=? WHERE id=?", (reason, entry["id"]))
        append_run_event(tx, run_id, "input.not_applied", {"input_id": entry["id"], "input_seq": entry["input_seq"],
               "status": "not_applied", "reason": reason}, now)
    content, message_id = "Cancelled before execution started.", "message_" + uuid4().hex
    messages.create(tx, {"id": message_id, "session_id": row["session_id"], "run_id": run_id,
        "role": "assistant", "status": "final", "version": 1, "content": content,
        "content_offset": len(content), "content_hash": hashlib.sha256(content.encode()).hexdigest(),
        "created_at": now, "source_model_step_id": None, "source_attempt_id": None,
        "source_input_entry_id": None, "based_input_seq": row["applied_input_seq"],
        "context_revision": row["context_revision"], "usage_class": "run_result", "superseded_reason": None})
    tx.execute("UPDATE runs SET result_message_id=? WHERE id=?", (message_id, run_id))
    append_run_event(tx, run_id, "run.finished", {"status": "cancelled", "validation_status": "not_run",
           "finished_at": now, "result_message_id": message_id}, now)
    return {"run_id": run_id, "status": "cancelled", "run_version": row["version"] + 1,
            "result_message_id": message_id}
