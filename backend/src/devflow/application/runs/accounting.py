"""Validate persisted ledger facts and project the accounting contract of each Run mode."""

from __future__ import annotations

from typing import Any

from contracts.run_accounting_v1 import CONTRACT_VERSION, encode_accounting
from contracts.validation import loads, validate
from devflow.application.common.errors import StorageError
from devflow.application.runs.limits import RunLimits
from devflow.application.runs.ports import RunRow

_CORRUPT = "RUN_ACCOUNTING_CORRUPT"


def budget_projection(
    config: RunRow, account: RunRow | None, *, graphs: int, unknown: bool, estimated: bool
) -> dict[str, Any]:
    # A queued Run has fixed limits before its first model ledger is allocated.
    result = {
        "version": 1 if account is None else account["version"],
        "limits": loads(config["budget_limits"]),
        "consumed": {
            "model_attempts": 0 if account is None else account["model_attempts"],
            "tokens": 0 if account is None else account["consumed_tokens"],
            "graph_steps": graphs,
            "active_seconds": 0 if account is None else account["active_seconds"],
        },
        "reserved": {
            "model_attempts": 0,
            "tokens": 0 if account is None else account["reserved_tokens"],
            "graph_steps": 0,
            "active_seconds": 0 if account is None else account["reserved_seconds"],
        },
        "deadline_at": config["deadline_at"],
        "measurement_quality": "unknown" if unknown else "estimated" if estimated else "measured",
    }
    validate("api.schema.json", result, "Budget", version=2)
    return result


def loop_projection(
    run_id: str,
    limits: RunLimits,
    *,
    config_hash: str,
    account: RunRow | None,
    steps: int,
    attempts: RunRow,
    graphs: int,
    active: RunRow | None,
) -> dict[str, Any]:
    """Cross-check account totals before reporting consumed and outstanding work."""
    try:
        if account is None:
            if steps or attempts["attempts"] or active is not None:
                raise StorageError(_CORRUPT)
            seconds, reserved_seconds = 0.0, 0.0
        else:
            if (
                account["model_attempts"] != attempts["attempts"]
                or account["consumed_tokens"] != attempts["tokens"]
                or account["reserved_tokens"] != attempts["reserved_tokens"]
                or account["reserved_seconds"] != attempts["reserved_seconds"]
            ):
                raise StorageError(_CORRUPT)
            seconds, reserved_seconds = account["active_seconds"], account["reserved_seconds"]
        if active is not None and (
            active["limit_ns"] is not None or seconds != float(active["total_ns"]) / 1_000_000_000
        ):
            raise StorageError(_CORRUPT)
        result = {
            "contract_version": CONTRACT_VERSION,
            "run_id": run_id,
            "limits_ref": config_hash,
            "limits": {"mode": limits.mode, "max_loops": limits.max_loops},
            "consumed": {
                "logical_steps": steps,
                "model_attempts": attempts["attempts"],
                "tokens": attempts["tokens"],
                "graph_steps": graphs,
                "active_seconds": seconds,
            },
            "reserved": {"tokens": attempts["reserved_tokens"], "active_seconds": reserved_seconds},
            "measurement_quality": ("measured", "estimated", "unknown")[attempts["quality"] or 0],
        }
        encode_accounting(result)
        return result
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
        raise StorageError(_CORRUPT) from error
