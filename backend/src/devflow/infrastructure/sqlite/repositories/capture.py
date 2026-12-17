"""Bounded whole-store inventory queries used by runtime capture."""

import sqlite3

from devflow.infrastructure.sqlite.repositories.graph_segments import UNRETIRED_GRAPH_SEGMENTS


def has_unsettled_tools(reader: sqlite3.Connection) -> bool:
    return reader.execute(
        "SELECT 1 FROM tool_calls WHERE status IN ('started','unknown') "
        "OR reservation_id IS NOT NULL AND status='planned' LIMIT 1"
    ).fetchone() is not None


def has_unsettled_models(reader: sqlite3.Connection) -> bool:
    return reader.execute(
        "SELECT 1 FROM model_attempts a LEFT JOIN model_retirements r "
        "ON r.id=a.local_retirement_ref WHERE a.status IN ('reserved','requesting') "
        "OR r.attempt_id IS NULL OR r.attempt_id!=a.id OR r.execution_epoch!=a.execution_epoch "
        "OR r.worker_id!=a.worker_id OR r.request_task_done!=1 OR r.provider_closed!=1 LIMIT 1"
    ).fetchone() is not None


def has_unretired_segments(reader: sqlite3.Connection) -> bool:
    return reader.execute("SELECT 1 FROM (" + UNRETIRED_GRAPH_SEGMENTS + ") LIMIT 1").fetchone() is not None


def runs(reader: sqlite3.Connection, limit: int) -> list[sqlite3.Row]:
    return reader.execute(
        "SELECT r.*,c.graph_version,c.state_schema_version FROM runs r "
        "LEFT JOIN run_configurations c ON c.run_id=r.id ORDER BY r.id LIMIT ?", (limit,)
    ).fetchall()


def claimed_run_ids(reader: sqlite3.Connection) -> set[str]:
    return {str(row[0]) for row in reader.execute("SELECT run_id FROM workspace_claims")}


def has_history(reader: sqlite3.Connection, run_id: str) -> bool:
    return any(
        reader.execute(f"SELECT 1 FROM {table} WHERE run_id=? LIMIT 1", (run_id,)).fetchone() is not None
        for table in ("graph_segments", "model_attempts", "tool_calls", "active_time_intervals")
    )
