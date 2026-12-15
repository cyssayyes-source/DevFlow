"""Bind one Run clock to the actual execution owners and verified idle facts."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import sqlite3
from typing import Any

from devflow.agent.graph_documents import encode_graph_document
from devflow.infrastructure.sqlite import SqliteUnitOfWork
from devflow.runtime.active_time import RunActiveTime
from devflow.infrastructure.sqlite.repositories.events import append_accounting_update
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.application.common.errors import StorageError
from devflow.application.common.time import utc_timestamp
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.validation import canonical_bytes


class RunActivityService:
    """Internal owner binding; periodic supervision is a separate capability.

    Ordinary segment drains leave the interval open, including retry boundaries.
    Only the original owners' joint proof can stop the clock for a human wait.
    """

    def __init__(self, scheduler: RunScheduler, ledger: RunActiveTime, *,
                 coordinator: GraphCoordinator, models: ModelGateway, tools: ReadOnlyToolGateway) -> None:
        if (ledger.scheduler is not scheduler or coordinator._scheduler is not scheduler
                or models.scheduler is not scheduler or tools._scheduler is not scheduler
                or scheduler.activity is not None):
            raise ValueError("Run activity requires the unique shared execution owners")
        self.scheduler, self.ledger = scheduler, ledger
        self.coordinator, self.models, self.tools = coordinator, models, tools
        self._watchers: dict[GraphIdentity, Callable[[], None]] = {}
        scheduler.activity = self

    def register_watch(self, identity: GraphIdentity, wake: Callable[[], None]) -> None:
        if identity in self._watchers or len(self._watchers) >= 64:
            raise AdmissionDenied("ACTIVE_TIME_SUPERVISOR_CONFLICT")
        self._watchers[identity] = wake

    def release_watch(self, identity: GraphIdentity, wake: Callable[[], None]) -> None:
        if self._watchers.get(identity) is wake:
            self._watchers.pop(identity)

    def _wake(self, identity: GraphIdentity) -> None:
        wake = self._watchers.get(identity)
        if wake is not None:
            wake()

    def before_reservation(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> None:
        version = self.ledger.snapshot(tx, identity)["version"]
        self.ledger.require_available(tx, identity)
        self.ledger.begin(tx, identity)
        self.ledger.checkpoint(tx, identity)
        self._changed(tx, identity, version)
        self._wake(identity)

    def _changed(self, tx: SqliteUnitOfWork, identity: GraphIdentity, version: int) -> None:
        if self.ledger.snapshot(tx, identity)["version"] != version:
            append_accounting_update(tx, identity.run_id, utc_timestamp(self.scheduler.clock()))

    def checkpoint_in(self, tx: SqliteUnitOfWork, identity: GraphIdentity) -> dict[str, Any]:
        result, changed = self.ledger.checkpoint_with_change(tx, identity)
        if changed:
            append_accounting_update(tx, identity.run_id, utc_timestamp(self.scheduler.clock()))
        return result

    @staticmethod
    def _proof(kind: str, evidence: dict[str, Any]) -> dict[str, str]:
        return {"kind": kind, "sha256": hashlib.sha256(canonical_bytes(evidence)).hexdigest()}

    def close_pause(self, tx: SqliteUnitOfWork, identity: GraphIdentity, evidence: dict[str, Any]) -> None:
        self._close(tx, identity, "pause", self._proof("pause-quiescence.v1", evidence))

    def close_terminal(self, tx: SqliteUnitOfWork, identity: GraphIdentity, evidence: dict[str, Any]) -> None:
        self._close(tx, identity, "terminal", self._proof("terminal-quiescence.v1", evidence))

    def _close(self, tx: SqliteUnitOfWork, identity: GraphIdentity, reason: str, evidence: dict[str, Any]) -> None:
        interval = self.ledger.snapshot(tx, identity)["interval"]
        if interval is not None and interval["status"] == "open":
            version = self.ledger.snapshot(tx, identity)["version"]
            self.ledger.close(tx, identity, reason=reason, evidence=evidence)
            self._changed(tx, identity, version)
            self._wake(identity)

    def checkpoint(self, identity: GraphIdentity) -> dict[str, Any]:
        """Persist a measured difference; never accepts caller-reported elapsed time."""
        try:
            with self.scheduler.database.transaction() as tx:
                result = self.checkpoint_in(tx, identity)
                tx.commit()
                return result
        except (StorageError, sqlite3.DatabaseError):
            self.scheduler.health.storage_fault("ACTIVE_TIME_STORAGE_UNAVAILABLE")
            raise

    def confirm_human_wait(self, position: GraphPosition) -> None:
        if position.kind != "human_wait" or not position.waits:
            return
        identity = position.identity
        try:
            with self.scheduler.database.transaction() as tx:
                if not self.ledger.managed(tx, identity):
                    return
                self.scheduler.require_ready()
                run = tx.execute("SELECT * FROM runs WHERE id=?", (identity.run_id,)).fetchone()
                segment = tx.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid DESC LIMIT 1",
                                     (identity.run_id,)).fetchone()
                if (run is None or segment is None or segment["status"] != "settled"
                        or segment["position"] != encode_graph_document(position).decode()
                        or run["status"] not in {"waiting_input", "waiting_approval"}):
                    raise AdmissionDenied("ACTIVE_TIME_WAIT_UNVERIFIED")
                for wait in position.waits:
                    field = "blocking_question_id" if wait.binding.kind == "question" else "blocking_approval_id"
                    if run[field] != wait.binding.wait_id:
                        raise AdmissionDenied("ACTIVE_TIME_WAIT_UNVERIFIED")
                facts = {"position": encode_graph_document(position).decode(),
                         "graph": self.coordinator.quiescence_check(tx, identity),
                         "models": self.models.quiescence_check(tx, identity),
                         "tools": self.tools.quiescence_check(tx, identity)}
                self._close(tx, identity, "human", self._proof("human-quiescence.v1", facts))
                tx.commit()
        except (StorageError, sqlite3.DatabaseError):
            self.scheduler.health.storage_fault("ACTIVE_TIME_STORAGE_UNAVAILABLE")
            raise
