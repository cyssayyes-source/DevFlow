"""Read frozen limits and both accounting ledgers in the caller's snapshot or unit of work."""

from __future__ import annotations

from collections.abc import Sequence
import sqlite3
from typing import Any, Protocol

from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.runs.accounting import budget_projection, loop_projection
from devflow.application.runs.limits import RunLimits, verified_limits
from devflow.infrastructure.sqlite import SqliteUnitOfWork


class AccountingReader(Protocol):
    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> sqlite3.Cursor: ...


def active_time_run(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT r.*,c.graph_version,c.state_schema_version,c.budget_limits FROM runs r "
        "JOIN run_configurations c ON c.run_id=r.id WHERE r.id=?", (run_id,)
    ).fetchone()
    return row


def _configuration(reader: AccountingReader, run_id: str) -> sqlite3.Row:
    row: sqlite3.Row | None = reader.execute(
        "SELECT config_snapshot,config_hash,budget_limits,deadline_at FROM run_configurations WHERE run_id=?",
        (run_id,),
    ).fetchone()
    if row is None:
        raise AdmissionDenied("RUN_CONFIGURATION_UNAVAILABLE")
    return row


def read_run_limits(reader: AccountingReader, run_id: str) -> RunLimits:
    return verified_limits(_configuration(reader, run_id), run_id)


def budget_account(reader: AccountingReader, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = reader.execute("SELECT * FROM budget_accounts WHERE run_id=?", (run_id,)).fetchone()
    return row


def active_time_state(tx: AccountingReader, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM active_time_runs WHERE run_id=?", (run_id,)).fetchone()
    return row


def active_time_account(tx: AccountingReader, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT active_seconds FROM budget_accounts WHERE run_id=?", (run_id,)).fetchone()
    return row


def latest_active_interval(tx: AccountingReader, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute(
        "SELECT * FROM active_time_intervals WHERE run_id=? ORDER BY ordinal DESC LIMIT 1", (run_id,)
    ).fetchone()
    return row


def has_history_for_active_time(tx: SqliteUnitOfWork, run_id: str) -> bool:
    tables = (
        "graph_segments", "model_steps", "model_attempts", "tool_calls", "human_proposals",
        "approvals", "question_proposals", "questions", "input_applications", "context_assemblies",
        "generic_context_assemblies", "agent_context_snapshots", "agent_context_bindings",
        "agent_role_requests", "agent_decisions", "agent_plans", "agent_replans",
        "agent_completion_candidates", "agent_loop_events", "change_sets", "pause_confirmations",
    )
    return any(tx.execute(f"SELECT 1 FROM {table} WHERE run_id=? LIMIT 1", (run_id,)).fetchone() for table in tables)


def active_time_enrollment_blocker(tx: SqliteUnitOfWork, run_id: str) -> bool:
    if has_history_for_active_time(tx, run_id):
        return True
    checks = (
        "SELECT 1 FROM run_input_entries WHERE run_id=? AND status<>'received' LIMIT 1",
        "SELECT 1 FROM agent_plan_heads WHERE run_id=? AND plan_id IS NOT NULL LIMIT 1",
        "SELECT 1 FROM agent_loop_states WHERE run_id=? AND version<>0 LIMIT 1",
    )
    return any(tx.execute(query, (run_id,)).fetchone() for query in checks)


def insert_active_time_run(tx: SqliteUnitOfWork, run_id: str, mode: str, limit_ns: int | None) -> None:
    tx.execute("INSERT INTO active_time_runs(run_id,mode,limit_ns) VALUES(?,?,?)", (run_id, mode, limit_ns))


def insert_empty_budget_account(tx: SqliteUnitOfWork, run_id: str) -> None:
    tx.execute("INSERT INTO budget_accounts(run_id) VALUES (?)", (run_id,))


def usage_account(tx: SqliteUnitOfWork, run_id: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = tx.execute("SELECT * FROM budget_accounts WHERE run_id=?", (run_id,)).fetchone()
    return row


def insert_active_time_interval(
    tx: SqliteUnitOfWork, *, identifier: str, run_id: str, ordinal: int, graph_thread_id: str,
    epoch: int, worker_id: str, graph_version: str, schema_version: int, owner_token: str,
    origin_ns: int,
) -> None:
    tx.execute(
        "INSERT INTO active_time_intervals(id,run_id,ordinal,graph_thread_id,execution_epoch,worker_id,"
        "graph_version,state_schema_version,owner_token,origin_ns,high_water_ns,status) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,'open')",
        (identifier,run_id,ordinal,graph_thread_id,epoch,worker_id,graph_version,schema_version,owner_token,origin_ns,origin_ns),
    )


def close_active_time_interval(tx: SqliteUnitOfWork, identifier: str, high_water_ns: int,
                               reason: str, evidence: str) -> None:
    tx.execute("UPDATE active_time_intervals SET high_water_ns=?,status='closed',close_reason=?,close_evidence=? WHERE id=?",
               (high_water_ns,reason,evidence,identifier))


def advance_active_time_interval(tx: SqliteUnitOfWork, identifier: str, high_water_ns: int) -> None:
    tx.execute("UPDATE active_time_intervals SET high_water_ns=? WHERE id=?", (high_water_ns,identifier))


def read_budget(reader: AccountingReader, run_id: str) -> dict[str, Any]:
    config = reader.execute(
        "SELECT budget_limits,deadline_at FROM run_configurations WHERE run_id=?", (run_id,)
    ).fetchone()
    account = budget_account(reader, run_id)
    if config is None:
        raise AdmissionDenied("MODEL_BUDGET_UNAVAILABLE")
    unknown = reader.execute(
        "SELECT 1 FROM model_attempts WHERE run_id=? AND measurement_quality='unknown' LIMIT 1", (run_id,)
    ).fetchone()
    estimated = reader.execute(
        "SELECT 1 FROM model_attempts WHERE run_id=? AND measurement_quality='estimated' LIMIT 1", (run_id,)
    ).fetchone()
    graphs = reader.execute("SELECT count(*) FROM graph_segments WHERE run_id=?", (run_id,)).fetchone()[0]
    return budget_projection(
        config, account, graphs=graphs, unknown=unknown is not None, estimated=estimated is not None
    )


def read_loop_accounting(reader: AccountingReader, run_id: str) -> dict[str, Any]:
    """Caller holds a snapshot/UoW; reading neither advances time nor grants work.

    Steps include cancelled and superseded preparations. Attempts include unsent
    reservations; their ordinal is not their count. Tokens are charged estimates
    or measurements, and may decrease when original usage evidence is corrected.
    """
    config = _configuration(reader, run_id)
    limits = verified_limits(config, run_id)
    if limits.mode != "loop_only.v1":
        raise AdmissionDenied("LOOP_ACCOUNTING_REQUIRED")
    try:
        account = budget_account(reader, run_id)
        steps = reader.execute("SELECT count(*) FROM model_steps WHERE run_id=?", (run_id,)).fetchone()[0]
        attempts = reader.execute(
            "SELECT count(*) AS attempts,coalesce(sum(charged_tokens),0) AS tokens,"
            "coalesce(sum(CASE WHEN local_retirement_ref IS NULL THEN reserved_tokens ELSE 0 END),0) AS reserved_tokens,"
            "coalesce(sum(CASE WHEN local_retirement_ref IS NULL THEN reserved_seconds ELSE 0 END),0) AS reserved_seconds,"
            "max(CASE measurement_quality WHEN 'unknown' THEN 2 WHEN 'estimated' THEN 1 ELSE 0 END) AS quality "
            "FROM model_attempts WHERE run_id=?",
            (run_id,),
        ).fetchone()
        graphs = reader.execute("SELECT count(*) FROM graph_segments WHERE run_id=?", (run_id,)).fetchone()[0]
        active = reader.execute("SELECT total_ns,limit_ns FROM active_time_runs WHERE run_id=?", (run_id,)).fetchone()
        return loop_projection(
            run_id,
            limits,
            config_hash=config["config_hash"],
            account=account,
            steps=steps,
            attempts=attempts,
            graphs=graphs,
            active=active,
        )
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
        raise StorageError("RUN_ACCOUNTING_CORRUPT") from error
