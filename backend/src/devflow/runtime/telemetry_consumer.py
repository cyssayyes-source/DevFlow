"""Bounded, read-only consumption of original committed runtime metadata."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import replace
from hashlib import sha256
import math
import sqlite3
from threading import Event, Lock, Thread
import time

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.integrations.telemetry.ports import NoopTelemetry, TelemetryEvent, TelemetryLifecycle, TelemetryStats
from devflow.runtime.telemetry import (
    encode_event, observation_id, project_control, project_graph_segment,
    project_run, project_tool_call, project_wait,
)


_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


class CommittedTelemetryConsumer:
    """One optional reader plus the single owned export lifecycle.

    ModelGateway submits its exact committed evidence through offer(). Other
    kinds use bounded recent snapshots of explicitly watched original Runs.
    Sampling can omit intermediate states and older bursts; it is not an audit
    log, mandatory outbox, durable cursor, or source of business authority.
    """

    def __init__(self, database: SqliteDatabase, sink: TelemetryLifecycle, *,
                 sink_factory: Callable[[], TelemetryLifecycle] | None = None,
                 run_capacity: int = 64, entity_limit: int = 32,
                 revision_capacity: int = 4096, poll_interval: float = 1.0) -> None:
        for value, maximum in ((run_capacity, 64), (entity_limit, 128), (revision_capacity, 16384)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError("Invalid telemetry consumer capacity")
        if (type(poll_interval) not in (int, float) or not math.isfinite(poll_interval)
                or not 1 <= poll_interval <= 60):
            raise ValueError("Invalid telemetry consumer interval")
        self.database, self.sink = database, sink
        self._sink_factory = sink_factory
        self._enabled = sink_factory is not None or not isinstance(sink, NoopTelemetry)
        self._capacity, self._limit = run_capacity, entity_limit
        self._revision_capacity, self._interval = revision_capacity, float(poll_interval)
        self._runs: OrderedDict[str, int] = OrderedDict()
        self._seen: OrderedDict[str, tuple[int, str, str]] = OrderedDict()
        self._lock, self._poll_lock, self._close_lock = Lock(), Lock(), Lock()
        self._stop, self._wake = Event(), Event()
        self._thread: Thread | None = None
        self._accepting = True
        self._reader_closed = True
        self._close_deadline: float | None = None
        self._failed = self._dropped = self._duplicates = 0

    @property
    def enabled(self) -> bool:
        return self._enabled

    def start(self) -> None:
        if not self._enabled or self._thread is not None or not self._accepting:
            return
        if self._sink_factory is not None:
            factory, self._sink_factory = self._sink_factory, None
            try:
                self.sink = factory()
            except Exception:
                self._failed += 1
                self._enabled = False
                return
            self._enabled = not isinstance(self.sink, NoopTelemetry)
            if not self._enabled:
                return
        self._reader_closed = False
        thread = Thread(target=self._run, name="devflow-telemetry-reader", daemon=True)
        try:
            thread.start()
        except Exception:
            self._reader_closed = True
            raise
        self._thread = thread

    def watch_run(self, run_id: str) -> bool:
        if not self._enabled or not self._accepting:
            return False
        try:
            observation_id(run_id, "run", run_id)
        except Exception:
            self._dropped += 1
            return False
        if not self._lock.acquire(False):
            self._dropped += 1
            return False
        try:
            if run_id not in self._runs and len(self._runs) >= self._capacity:
                self._dropped += 1
                return False
            self._runs.setdefault(run_id, 0)
            self._wake.set()
            return True
        finally:
            self._lock.release()

    def offer(self, event: TelemetryEvent) -> bool:
        if not self._enabled or not self._accepting:
            return False
        try:
            document = encode_event(event)
            key = observation_id(event.run_id, event.kind, event.entity_id)
            digest = sha256(document).hexdigest()
            if not self._lock.acquire(False):
                self._dropped += 1
                return False
            try:
                if not self._accepting:
                    return False
                previous = self._seen.get(key)
                if previous is not None:
                    if previous[2] != event.identity_at or (previous[0] == event.revision and previous[1] != digest):
                        self._failed += 1
                        return False
                    if event.revision <= previous[0]:
                        self._duplicates += 1
                        return False
                # Mark before handing off: a full/ambiguous exporter is never
                # retried by a later database sample of the same revision.
                self._seen[key] = (event.revision, digest, event.identity_at)
                self._seen.move_to_end(key)
                if len(self._seen) > self._revision_capacity:
                    self._seen.popitem(last=False)
            finally:
                self._lock.release()
            return self.sink.offer(event)
        except Exception:
            self._failed += 1
            return False

    def _events(self, connection: sqlite3.Connection, run_id: str,
                control_cursor: int) -> Iterator[TelemetryEvent]:
        run = connection.execute(
            "SELECT id,version,status,execution_epoch,created_at,started_at,finished_at,"
            "coalesce((SELECT occurred_at FROM run_events WHERE run_id=r.id AND run_version=r.version "
            "ORDER BY seq LIMIT 1),finished_at,started_at,created_at) AS occurred_at "
            "FROM runs r WHERE id=?", (run_id,)).fetchone()
        if run is None:
            return
        yield project_run(dict(run), occurred_at=run["occurred_at"])
        for row in connection.execute(
            "SELECT id,run_id,execution_epoch,status,error_code,reserved_at,finished_at "
            "FROM graph_segments WHERE run_id=? AND status<>'reserved' ORDER BY rowid DESC LIMIT ?",
            (run_id, self._limit)):
            yield project_graph_segment(dict(row), revision=3 if row["status"] == "settled" else 2,
                                        occurred_at=row["finished_at"])
        for row in connection.execute(
            "SELECT c.id,c.run_id,c.execution_epoch,c.status,c.adopted,c.created_at,c.started_at,c.finished_at,"
            "coalesce(json_extract(c.result,'$.error_code'),json_extract(c.result,'$.reason_code')) "
            "AS error_code,m.model_step_id,m.attempt_id "
            "FROM tool_calls c LEFT JOIN role_tool_mappings m ON m.call_id=c.id AND m.run_id=c.run_id "
            "WHERE c.run_id=? AND c.finished_at IS NOT NULL ORDER BY c.rowid DESC LIMIT ?",
            (run_id, self._limit)):
            yield project_tool_call(dict(row), revision=1, occurred_at=row["finished_at"],
                error_code=row["error_code"], model_step_id=row["model_step_id"], attempt_id=row["attempt_id"])
        for table in ("approvals", "questions"):
            decided = ("decided_at" if table == "approvals" else
                       "(SELECT received_at FROM run_input_entries WHERE id=answer_input_id)")
            rows = connection.execute(
                f"SELECT id,run_id,execution_epoch,status,version,created_at,settled,unentered_recorded,"
                f"wait_position IS NOT NULL AS entered,{decided} AS decided_at,"
                "(SELECT finished_at FROM graph_segments WHERE id=confirmed_segment_id) AS confirmed_at,"
                + ("call_id " if table == "approvals" else "NULL AS call_id ")
                + f"FROM {table} WHERE run_id=? ORDER BY rowid DESC LIMIT ?", (run_id, self._limit))
            for row in rows:
                phase = ("consumed" if row["settled"] and row["entered"] else
                         "not_entered" if row["unentered_recorded"] else
                         "decided" if row["status"] == "skipped" else row["status"])
                revision = row["version"] * 8 + row["entered"] * 4 + row["unentered_recorded"] * 2 + row["settled"]
                yield project_wait(dict(row), revision=revision, phase=phase,
                                   occurred_at=(row["confirmed_at"] if row["settled"] else row["decided_at"])
                                   or row["confirmed_at"] or row["created_at"])
        for row in connection.execute(
            "SELECT seq,type,occurred_at,json_extract(payload,'$.pause_generation') AS generation,"
            "json_extract(payload,'$.to') AS target FROM run_events WHERE run_id=? AND seq>? "
            "AND type IN ('run.pause_requested','run.paused','run.continued','run.status_changed') "
            "ORDER BY seq LIMIT ?", (run_id, control_cursor, self._limit)):
            if row["type"] == "run.status_changed" and row["target"] != "cancelling":
                continue
            if row["generation"] is not None:
                origin = connection.execute(
                    "SELECT occurred_at FROM run_events WHERE run_id=? "
                    "AND type IN ('run.pause_requested','run.paused','run.continued') "
                    "AND json_extract(payload,'$.pause_generation')=? ORDER BY seq LIMIT 1",
                    (run_id, row["generation"])).fetchone()[0]
                entity = "pause_" + sha256(f"{run_id}:{row['generation']}".encode()).hexdigest()[:32]
            else:
                origin = row["occurred_at"]
                entity = "cancel_" + sha256(f"{run_id}:{row['seq']}".encode()).hexdigest()[:32]
            phase = {"run.pause_requested": "requested", "run.paused": "paused",
                     "run.continued": "continued", "run.status_changed": "cancel_requested"}[row["type"]]
            yield project_control({"id": entity, "run_id": run_id, "created_at": origin},
                revision=row["seq"], phase=phase, occurred_at=row["occurred_at"])

    def poll_once(self) -> None:
        """A bounded sample; normal assembly runs this only in the owned reader."""
        if not self._enabled or not self._accepting or not self._poll_lock.acquire(False):
            return
        try:
            with self._lock:
                watched = tuple(self._runs.items())
            for run_id, cursor in watched:
                if self._close_deadline is not None and time.monotonic() >= self._close_deadline:
                    return
                try:
                    # The exact initialized original path is read-only. A zero
                    # busy wait and VM deadline keep optional reads bounded.
                    reader = SqliteDatabase(self.database.path, busy_timeout_ms=0)
                    with reader.snapshot() as connection:
                        deadline = min(time.monotonic() + 0.05, self._close_deadline or float("inf"))
                        connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
                        events = tuple(self._events(connection, run_id, cursor))
                        state = connection.execute("SELECT status,last_event_seq FROM runs WHERE id=?", (run_id,)).fetchone()
                    # No transaction or cursor is retained while offering.
                    for event in events:
                        self.offer(event)
                    with self._lock:
                        if state is None or state["status"] in _TERMINAL:
                            self._runs.pop(run_id, None)
                        elif run_id in self._runs:
                            # A sample intentionally drops an excess control
                            # burst rather than maintaining a replay backlog.
                            self._runs[run_id] = state["last_event_seq"]
                except Exception:
                    self._failed += 1
        finally:
            self._poll_lock.release()

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                self._wake.clear()
                self.poll_once()
                self._wake.wait(self._interval)
            self.poll_once()
        finally:
            self._reader_closed = True

    def stats(self) -> TelemetryStats:
        try:
            original = self.sink.stats()
            return replace(original, failed=original.failed + self._failed,
                dropped=original.dropped + self._dropped, duplicates=original.duplicates + self._duplicates,
                closed=original.closed and self._reader_closed)
        except Exception:
            return TelemetryStats(failed=self._failed + 1)

    def close(self, timeout: float = 2.0) -> TelemetryStats:
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0.2 <= timeout <= 30:
            raise ValueError("Telemetry consumer close must be between 0.2 and 30 seconds")
        if not self._close_lock.acquire(False):
            return self.stats()
        try:
            deadline = time.monotonic() + timeout
            self._close_deadline = time.monotonic() + min(timeout / 2, 0.5)
            self._stop.set()
            self._wake.set()
            if self._thread is not None:
                self._thread.join(max(0.0, self._close_deadline - time.monotonic()))
            elif self._accepting:
                self.poll_once()
            self._accepting = False
            self._sink_factory = None
            try:
                self.sink.close(max(0.1, deadline - time.monotonic()))
            except Exception:
                self._failed += 1
            return self.stats()
        finally:
            self._close_lock.release()
