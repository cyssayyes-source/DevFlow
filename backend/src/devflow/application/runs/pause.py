"""Confirm a pause against the original execution owners and generation."""

from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from dataclasses import asdict
from datetime import datetime
import math
from typing import Any, Protocol, TypedDict

from contracts.validation import validate
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.ports import BusinessUnitOfWork
from devflow.application.common.time import utc_timestamp
from devflow.application.runs.ports import GraphIdentity, RunRow


class QuiescenceEvidence(TypedDict):
    graph: dict[str, Any]
    models: dict[str, Any]
    tools: dict[str, Any]


class PauseStore[Tx](Protocol):
    def execution_run(self, tx: Tx, run_id: str) -> RunRow | None: ...
    def pause_confirmation(self, tx: Tx, run_id: str, generation: int) -> RunRow | None: ...
    def has_workspace_claim(self, tx: Tx, workspace_id: str, run_id: str) -> bool: ...
    def has_unsettled_files(self, tx: Tx, run_id: str) -> bool: ...
    def has_unsettled_processes(self, tx: Tx, run_id: str) -> bool: ...
    def has_unsettled_budget(self, tx: Tx, run_id: str) -> bool: ...
    def confirm_pause(
        self,
        tx: Tx,
        run_id: str,
        generation: int,
        execution_epoch: int,
        worker_id: str,
        run_version: int,
        evidence: str,
        now: str,
    ) -> None: ...


class PauseConfirmation[Tx: BusinessUnitOfWork]:
    def __init__(
        self,
        *,
        store: PauseStore[Tx],
        transaction: Callable[[], AbstractContextManager[Tx]],
        worker_id: str,
        clock: Callable[[], datetime],
        require_ready: Callable[[], None],
        wait_quiescent: Callable[[GraphIdentity, float], Awaitable[bool]],
        collect: Callable[[Tx, GraphIdentity], QuiescenceEvidence],
        encode: Callable[[dict[str, Any]], bytes],
        close_activity: Callable[[Tx, GraphIdentity, dict[str, Any]], None],
    ) -> None:
        self.store, self.transaction = store, transaction
        self.worker_id, self.clock, self.require_ready = worker_id, clock, require_ready
        self.wait_quiescent, self.collect = wait_quiescent, collect
        self.encode, self.close_activity = encode, close_activity

    def _run(self, tx: Tx, identity: GraphIdentity, generation: int) -> RunRow:
        self.require_ready()
        row = self.store.execution_run(tx, identity.run_id)
        if row is None or (
            row["graph_thread_id"],
            row["execution_epoch"],
            row["worker_id"],
            row["graph_version"],
            row["state_schema_version"],
        ) != (
            identity.graph_thread_id,
            identity.execution_epoch,
            self.worker_id,
            identity.graph_version,
            identity.state_schema_version,
        ):
            raise AdmissionDenied("EXECUTION_IDENTITY_CONFLICT")
        if row["pause_generation"] != generation:
            raise AdmissionDenied("PAUSE_GENERATION_CONFLICT")
        if (
            row["pause_status"] not in {"requested", "paused"}
            or row["status"] not in {"running", "waiting_approval", "waiting_input"}
            or row["cancel_requested_at"] is not None
            or row["stop_reason"] is not None
        ):
            raise AdmissionDenied("PAUSE_CONFIRMATION_NOT_READY")
        return row

    def _prior(self, tx: Tx, run: RunRow, identity: GraphIdentity) -> dict[str, Any] | None:
        row = self.store.pause_confirmation(tx, identity.run_id, run["pause_generation"])
        if row is None:
            if run["pause_status"] == "paused":
                raise AdmissionDenied("PAUSE_EVIDENCE_REQUIRED")
            return None
        if (
            row["execution_epoch"] != identity.execution_epoch
            or row["worker_id"] != self.worker_id
            or run["pause_status"] != "paused"
        ):
            raise AdmissionDenied("PAUSE_EVIDENCE_CONFLICT")
        return {
            "run_id": identity.run_id,
            "pause_generation": run["pause_generation"],
            "pause_status": "paused",
            "run_version": row["run_version"],
            "paused_at": row["confirmed_at"],
        }

    def _evidence(self, tx: Tx, identity: GraphIdentity, run: RunRow) -> dict[str, Any]:
        if not self.store.has_workspace_claim(tx, run["workspace_id"], identity.run_id):
            raise AdmissionDenied("WORKSPACE_CLAIM_REQUIRED")
        facts: dict[str, Any] = {
            **self.collect(tx, identity),
            "identity": asdict(identity),
            "worker_id": self.worker_id,
        }
        if self.store.has_unsettled_files(tx, identity.run_id):
            raise AdmissionDenied("PAUSE_FILE_UNSETTLED")
        if self.store.has_unsettled_processes(tx, identity.run_id):
            raise AdmissionDenied("PAUSE_PROCESS_UNSETTLED")
        if self.store.has_unsettled_budget(tx, identity.run_id):
            raise AdmissionDenied("PAUSE_BUDGET_UNSETTLED")
        return facts

    async def confirm(
        self, identity: GraphIdentity, *, expected_pause_generation: int, timeout: float
    ) -> dict[str, Any]:
        validate("api.schema.json", {"expected_pause_generation": expected_pause_generation}, "PauseRequest", version=2)
        if isinstance(timeout, bool) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Pause confirmation timeout must be in (0, 60]")
        with self.transaction() as tx:
            run = self._run(tx, identity, expected_pause_generation)
            prior = self._prior(tx, run, identity)
            if prior is not None:
                return prior

        if not await self.wait_quiescent(identity, timeout):
            raise AdmissionDenied("PAUSE_QUIESCENCE_UNVERIFIED")

        # A continue or a newer pause can win while the owners are draining.
        with self.transaction() as tx:
            run = self._run(tx, identity, expected_pause_generation)
            prior = self._prior(tx, run, identity)
            if prior is not None:
                return prior
            evidence = self._evidence(tx, identity, run)
            encoded = self.encode(evidence)
            if len(encoded) > 8 * 1024 * 1024:
                raise AdmissionDenied("PAUSE_EVIDENCE_TOO_LARGE")
            now = utc_timestamp(self.clock())
            self.close_activity(tx, identity, evidence)
            version = run["version"] + 1
            self.store.confirm_pause(
                tx,
                identity.run_id,
                expected_pause_generation,
                identity.execution_epoch,
                self.worker_id,
                version,
                encoded.decode(),
                now,
            )
            self.require_ready()
            tx.commit()
            return {
                "run_id": identity.run_id,
                "pause_generation": expected_pause_generation,
                "pause_status": "paused",
                "run_version": version,
                "paused_at": now,
            }
