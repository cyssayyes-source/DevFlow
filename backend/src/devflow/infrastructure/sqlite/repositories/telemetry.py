"""Bounded read snapshots for optional telemetry projection."""

from dataclasses import dataclass
import sqlite3


@dataclass(frozen=True, slots=True)
class RunSample:
    run: sqlite3.Row | None
    graph_segments: list[sqlite3.Row]
    tool_calls: list[sqlite3.Row]
    waits: tuple[list[sqlite3.Row], list[sqlite3.Row]]
    controls: list[sqlite3.Row]
    state: sqlite3.Row | None


def sample(connection: sqlite3.Connection, run_id: str, control_cursor: int, limit: int) -> RunSample:
    run = connection.execute(
        "SELECT id,version,status,execution_epoch,created_at,started_at,finished_at,"
        "coalesce((SELECT occurred_at FROM run_events WHERE run_id=r.id AND run_version=r.version "
        "ORDER BY seq LIMIT 1),finished_at,started_at,created_at) AS occurred_at FROM runs r WHERE id=?",
        (run_id,),
    ).fetchone()
    graph_segments = connection.execute(
        "SELECT id,run_id,execution_epoch,status,error_code,reserved_at,finished_at FROM graph_segments "
        "WHERE run_id=? AND status<>'reserved' ORDER BY rowid DESC LIMIT ?", (run_id, limit)
    ).fetchall()
    tool_calls = connection.execute(
        "SELECT c.id,c.run_id,c.execution_epoch,c.status,c.adopted,c.created_at,c.started_at,c.finished_at,"
        "coalesce(json_extract(c.result,'$.error_code'),json_extract(c.result,'$.reason_code')) AS error_code,"
        "m.model_step_id,m.attempt_id FROM tool_calls c LEFT JOIN role_tool_mappings m "
        "ON m.call_id=c.id AND m.run_id=c.run_id WHERE c.run_id=? AND c.finished_at IS NOT NULL "
        "ORDER BY c.rowid DESC LIMIT ?", (run_id, limit)
    ).fetchall()
    def wait_rows(table: str, decided: str) -> list[sqlite3.Row]:
        return connection.execute(
            f"SELECT id,run_id,execution_epoch,status,version,created_at,settled,unentered_recorded,"
            f"wait_position IS NOT NULL AS entered,{decided} AS decided_at,"
            "(SELECT finished_at FROM graph_segments WHERE id=confirmed_segment_id) AS confirmed_at,"
            + ("call_id " if table == "approvals" else "NULL AS call_id ")
            + f"FROM {table} WHERE run_id=? ORDER BY rowid DESC LIMIT ?", (run_id, limit)
        ).fetchall()

    waits = (wait_rows("approvals", "decided_at"),
             wait_rows("questions", "(SELECT received_at FROM run_input_entries WHERE id=answer_input_id)"))
    controls = connection.execute(
        "SELECT seq,type,occurred_at,json_extract(payload,'$.pause_generation') AS generation,"
        "json_extract(payload,'$.to') AS target,"
        "coalesce((SELECT occurred_at FROM run_events origin WHERE origin.run_id=event.run_id "
        "AND origin.type IN ('run.pause_requested','run.paused','run.continued') "
        "AND json_extract(origin.payload,'$.pause_generation')=json_extract(event.payload,'$.pause_generation') "
        "ORDER BY origin.seq LIMIT 1),occurred_at) AS origin_at "
        "FROM run_events event WHERE run_id=? AND seq>? "
        "AND type IN ('run.pause_requested','run.paused','run.continued','run.status_changed') "
        "ORDER BY seq LIMIT ?", (run_id, control_cursor, limit)
    ).fetchall()
    state = connection.execute("SELECT status,last_event_seq FROM runs WHERE id=?", (run_id,)).fetchone()
    return RunSample(run, graph_segments, tool_calls, waits, controls, state)
