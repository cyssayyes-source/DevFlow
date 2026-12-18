"""Durable evidence emitted by desktop startup and shutdown."""

from dataclasses import dataclass

from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.infrastructure.sqlite.repositories import runs
from devflow.infrastructure.sqlite.repositories.events import append_run_event


def database_integrity_ok(tx: SqliteUnitOfWork) -> bool:
    return tx.execute("PRAGMA quick_check").fetchall()[0][0] == "ok" and not tx.execute(
        "PRAGMA foreign_key_check"
    ).fetchall()


def insert_evidence(
    tx: SqliteUnitOfWork, evidence_id: str, instance_id: str, shutdown_id: str | None,
    kind: str, evidence: str, now: str,
) -> None:
    tx.execute(
        "INSERT INTO backend_lifecycle_evidence VALUES (?,?,?,?,?,?)",
        (evidence_id, instance_id, shutdown_id, kind, evidence, now),
    )


@dataclass(frozen=True, slots=True)
class SqliteRunTransitions:
    """Keep each status change and its event in the lifecycle transaction."""

    tx: SqliteUnitOfWork
    now: str

    def _changed(self, run_id: str, previous: str, target: str) -> None:
        if previous != target:
            append_run_event(
                self.tx, run_id, "run.status_changed", {"from": previous, "to": target}, self.now
            )

    def recovering(self, run_id: str, previous: str) -> None:
        runs.mark_recovering(self.tx, run_id)
        self._changed(run_id, previous, "recovering")

    def require_recovery(self, run_id: str, reason: str) -> None:
        runs.mark_recovery_required(self.tx, run_id, reason)
        self._changed(run_id, "recovering", "recovery_required")

    def request_cancellation(self, run_id: str, previous: str) -> None:
        runs.request_cancellation(self.tx, run_id, self.now)
        self._changed(run_id, previous, "cancelling")
