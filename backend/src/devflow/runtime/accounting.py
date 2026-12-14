"""Read persisted accounting in the caller's original SQLite read transaction."""

from __future__ import annotations

from collections.abc import Sequence
import sqlite3
from typing import Any, Protocol

from contracts.run_accounting_v1 import CONTRACT_VERSION, encode_accounting
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.runtime.run_limits import read_run_limits


class AccountingReader(Protocol):
    def execute(self, sql: str, parameters: Sequence[Any] = ()) -> sqlite3.Cursor: ...


_CORRUPT = "RUN_ACCOUNTING_CORRUPT"


def read_loop_accounting(reader: AccountingReader, run_id: str) -> dict[str, Any]:
    """Caller holds a snapshot/UoW; reading neither advances time nor grants work.

    Steps include cancelled and superseded preparations. Attempts include unsent
    reservations; their ordinal is not their count. Tokens are charged estimates
    or measurements, and may decrease when original usage evidence is corrected.
    """
    limits = read_run_limits(reader, run_id)
    if limits.mode != "loop_only.v1":
        raise AdmissionDenied("LOOP_ACCOUNTING_REQUIRED")
    try:
        config = reader.execute("SELECT config_hash FROM run_configurations WHERE run_id=?", (run_id,)).fetchone()
        account = reader.execute("SELECT * FROM budget_accounts WHERE run_id=?", (run_id,)).fetchone()
        steps = reader.execute("SELECT count(*) FROM model_steps WHERE run_id=?", (run_id,)).fetchone()[0]
        attempts = reader.execute(
            "SELECT count(*) AS attempts,coalesce(sum(charged_tokens),0) AS tokens,"
            "coalesce(sum(CASE WHEN local_retirement_ref IS NULL THEN reserved_tokens ELSE 0 END),0) AS reserved_tokens,"
            "coalesce(sum(CASE WHEN local_retirement_ref IS NULL THEN reserved_seconds ELSE 0 END),0) AS reserved_seconds,"
            "max(CASE measurement_quality WHEN 'unknown' THEN 2 WHEN 'estimated' THEN 1 ELSE 0 END) AS quality "
            "FROM model_attempts WHERE run_id=?", (run_id,)).fetchone()
        graphs = reader.execute("SELECT count(*) FROM graph_segments WHERE run_id=?", (run_id,)).fetchone()[0]
        active = reader.execute("SELECT total_ns,limit_ns FROM active_time_runs WHERE run_id=?", (run_id,)).fetchone()
        if account is None:
            if steps or attempts["attempts"] or active is not None:
                raise StorageError(_CORRUPT)
            seconds, reserved_seconds = 0.0, 0.0
        else:
            if (account["model_attempts"] != attempts["attempts"] or account["consumed_tokens"] != attempts["tokens"]
                    or account["reserved_tokens"] != attempts["reserved_tokens"]
                    or account["reserved_seconds"] != attempts["reserved_seconds"]):
                raise StorageError(_CORRUPT)
            seconds, reserved_seconds = account["active_seconds"], account["reserved_seconds"]
        if active is not None and (active["limit_ns"] is not None or seconds != float(active["total_ns"]) / 1_000_000_000):
            raise StorageError(_CORRUPT)
        result = {"contract_version": CONTRACT_VERSION, "run_id": run_id, "limits_ref": config["config_hash"],
                  "limits": {"mode": limits.mode, "max_loops": limits.max_loops},
                  "consumed": {"logical_steps": steps, "model_attempts": attempts["attempts"],
                               "tokens": attempts["tokens"], "graph_steps": graphs, "active_seconds": seconds},
                  "reserved": {"tokens": attempts["reserved_tokens"], "active_seconds": reserved_seconds},
                  "measurement_quality": ("measured", "estimated", "unknown")[attempts["quality"] or 0]}
        encode_accounting(result)
        return result
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
        raise StorageError(_CORRUPT) from error
