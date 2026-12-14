"""Budget projection shared by ledger events and consistent read snapshots."""

from __future__ import annotations

from collections.abc import Sequence
import sqlite3
from typing import Any, Protocol

from contracts.validation import loads, validate
from devflow.application.common.errors import AdmissionDenied


class BudgetReader(Protocol):
    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> sqlite3.Cursor: ...


def read_budget(reader: BudgetReader, run_id: str) -> dict[str, Any]:
    config = reader.execute("SELECT budget_limits,deadline_at FROM run_configurations WHERE run_id=?", (run_id,)).fetchone()
    account = reader.execute("SELECT * FROM budget_accounts WHERE run_id=?", (run_id,)).fetchone()
    if config is None:
        raise AdmissionDenied("MODEL_BUDGET_UNAVAILABLE")
    unknown = reader.execute("SELECT 1 FROM model_attempts WHERE run_id=? AND measurement_quality='unknown' LIMIT 1", (run_id,)).fetchone()
    estimated = reader.execute("SELECT 1 FROM model_attempts WHERE run_id=? AND measurement_quality='estimated' LIMIT 1", (run_id,)).fetchone()
    graphs = reader.execute("SELECT count(*) FROM graph_segments WHERE run_id=?", (run_id,)).fetchone()[0]
    # A queued Run has fixed limits before its first model ledger is allocated.
    result = {"version": 1 if account is None else account["version"], "limits": loads(config["budget_limits"]),
              "consumed": {"model_attempts": 0 if account is None else account["model_attempts"],
                           "tokens": 0 if account is None else account["consumed_tokens"], "graph_steps": graphs,
                           "active_seconds": 0 if account is None else account["active_seconds"]},
              "reserved": {"model_attempts": 0, "tokens": 0 if account is None else account["reserved_tokens"],
                           "graph_steps": 0, "active_seconds": 0 if account is None else account["reserved_seconds"]},
              "deadline_at": config["deadline_at"],
              "measurement_quality": "unknown" if unknown else "estimated" if estimated else "measured"}
    validate("api.schema.json", result, "Budget", version=2)
    return result
