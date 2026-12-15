"""Tool ledger queries. The caller owns snapshot and transaction lifetimes."""

import sqlite3

from devflow.application.tool_execution.settle import CallReceipt


def receipt(connection: sqlite3.Connection, call_id: str) -> CallReceipt | None:
    row = connection.execute(
        """SELECT c.request, c.request_hash, c.status, c.result, c.adopted,
                  c.result_projection_id, o.id AS observation_id
             FROM tool_calls c LEFT JOIN tool_observations o ON o.call_id = c.id
            WHERE c.id = ?""",
        (call_id,),
    ).fetchone()
    if row is None:
        return None
    return CallReceipt(
        row["request"], row["request_hash"], row["status"], row["result"],
        bool(row["adopted"]), row["result_projection_id"], row["observation_id"],
    )
