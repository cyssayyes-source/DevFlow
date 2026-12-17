"""Read frozen limits and both accounting ledgers in the caller's snapshot or unit of work."""

from __future__ import annotations

from collections.abc import Sequence
import sqlite3
from typing import Any, Protocol

from devflow.application.common.errors import AdmissionDenied, StorageError
from devflow.application.runs.accounting import budget_projection, loop_projection
from devflow.application.runs.limits import RunLimits, verified_limits


class AccountingReader(Protocol):
    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> sqlite3.Cursor: ...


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
