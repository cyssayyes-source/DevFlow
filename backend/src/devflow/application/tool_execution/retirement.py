"""Pure retirement evidence checks for a tool execution owner."""

from __future__ import annotations

from collections.abc import Iterable, Set
from dataclasses import asdict
from typing import Any

from devflow.application.runs.graph import GraphIdentity
from devflow.application.common.errors import AdmissionDenied
from devflow.application.tool_execution.settle import TERMINAL
from devflow.tools.validation import digest
from contracts.validation import loads


def validate_retirement_facts(
    identity: GraphIdentity,
    *,
    worker_id: str,
    execution_identity: tuple[Any, ...] | None,
    rows: Iterable[Any],
    owned_calls: Set[str],
    cleanup_pending: Set[str],
    stopped: Set[GraphIdentity],
    drained: Set[GraphIdentity],
    closed: bool,
    quiescent: bool,
) -> dict[str, Any]:
    """Verify every owned call has a durable terminal outcome for this owner."""
    if (
        (quiescent and (closed or identity in stopped))
        or (not quiescent and (identity not in stopped or identity not in drained))
    ):
        raise AdmissionDenied("TOOL_RETIREMENT_UNVERIFIED")
    if cleanup_pending & owned_calls:
        raise AdmissionDenied("TOOL_RETIREMENT_UNVERIFIED")
    expected_identity = (
        identity.execution_epoch,
        worker_id,
        identity.graph_thread_id,
        identity.graph_version,
        identity.state_schema_version,
    )
    if execution_identity is None or execution_identity != expected_identity:
        raise AdmissionDenied("EXECUTION_EPOCH_CONFLICT")

    rows = list(rows)
    for row in rows:
        if (
            quiescent
            and row["id"] in owned_calls
            and row["execution_epoch"] == identity.execution_epoch
            and row["worker_id"] == worker_id
            and row["status"] == "planned"
            and row["reservation_id"] is None
            and row["result"] is None
            and row["finished_at"] is None
        ):
            continue
        if (
            row["id"] not in owned_calls
            or row["execution_epoch"] != identity.execution_epoch
            or row["worker_id"] != worker_id
            or row["status"] not in TERMINAL - {"unknown"}
            or row["result"] is None
            or row["finished_at"] is None
        ):
            raise AdmissionDenied("TOOL_RETIREMENT_UNVERIFIED")
    return {
        "identity": asdict(identity),
        "worker_id": worker_id,
        "calls": [
            {**dict(row), "result": None if row["result"] is None else digest(loads(row["result"]))}
            for row in rows
        ],
    }
