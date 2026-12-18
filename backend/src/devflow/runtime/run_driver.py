"""Retain a serial, same-owner Run loop over the existing business services."""

from __future__ import annotations
from devflow.application.common.errors import ArtifactError

import asyncio
from dataclasses import asdict, dataclass
from hashlib import sha256
import math
import sqlite3
from typing import Any, Literal

from contracts.validation import loads
from devflow.agent.graph_documents import encode_graph_document
from devflow.context.builder import ContextError
from devflow.runtime.activity import RunActivityService
from devflow.runtime.agent_runtime import AgentRuntimeService
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.compaction_driver import CompactionRunBoundary
from devflow.runtime.compaction_versions import ADOPTED_SUCCESSOR_GRAPHS
from devflow.runtime.failure import RunFailureService
from devflow.runtime.finalization import RunFinalizer
from devflow.runtime.pause import RunPauseService
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION
from devflow.agent.state.compaction_adopted import ADOPTED_GRAPH_VERSION
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.agent.state.ports import GraphIdentity, GraphPosition
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.infrastructure.sqlite.repositories import run_intents
from devflow.infrastructure.sqlite.repositories import runs as run_repository
from devflow.runtime.runs import RunCreationError, RunService
from devflow.runtime.supervision import RunSupervisor
from devflow.runtime.workspace_validation import WorkspaceValidationPolicies
from devflow.tools.validation import canonical_bytes


_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})
_PASSIVE = frozenset({"LIFECYCLE_INGRESS_CLOSED", "ADMISSION_CLOSED", "RUN_PAUSED",
    "PAUSE_GENERATION_CONFLICT", "PAUSE_CONFIRMATION_NOT_READY", "PAUSE_QUIESCENCE_UNVERIFIED",
    "CANCELLATION_DRAIN_UNVERIFIED", "FAILURE_DRAIN_UNVERIFIED"})


@dataclass(frozen=True, slots=True)
class RunDriverOutcome:
    status: Literal["succeeded", "failed", "cancelled", "stopped", "refused"]
    reason: str | None
    position: GraphPosition | None


class RunDriver:
    """One retained loop, restricted to a newly configured original execution.

    Each turn enters lifecycle ingress. Idle polling holds no maintenance
    privilege; capture can therefore suspend the original budget watcher while
    this loop waits. A refusal preserves the business state and claim.
    """

    def __init__(self, runtime: AgentRuntimeService, runs: RunService,
                 activity: RunActivityService, identity: GraphIdentity, *,
                 projection_policy: ApprovalRedactionPolicy, poll_interval: float = 0.1,
                 drain_timeout: float = 5.0,
                 compaction: CompactionRunBoundary | None = None) -> None:
        scheduler, coordinator = runtime.scheduler, activity.coordinator
        if (activity.scheduler is not scheduler or scheduler.activity is not activity
                or activity.models is not runtime.gateway or activity.tools is not runtime.tools.gateway
                or runs.database is not scheduler.database or runs.health is not scheduler.health
                or coordinator.human is not runtime.tools.human or coordinator.inputs is not runtime.inputs
                or runtime.gateway.checkpoint_check != coordinator.verify_prepared_step):
            raise ValueError("Run driver requires the exact original services and checkpoint verifier")
        adopted_graph = (identity.graph_version, identity.state_schema_version) in ADOPTED_SUCCESSOR_GRAPHS
        if ((compaction is not None) != adopted_graph or compaction is not None and (
                type(compaction) is not CompactionRunBoundary or compaction.runtime is not runtime
                or compaction.coordinator is not coordinator)):
            raise ValueError("Adopted Run driver requires explicit original compaction services")
        for value, minimum, maximum in ((poll_interval, 0.01, 1), (drain_timeout, 0.001, 60)):
            if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
                raise ValueError("Run driver timing must be bounded")
        self.runtime, self.runs, self.activity, self.identity = runtime, runs, activity, identity
        self.scheduler, self.coordinator = scheduler, coordinator
        self.compaction = compaction
        self.pause = RunPauseService(scheduler, coordinator=coordinator,
            models=activity.models, tools=activity.tools)
        self.cancellation = RunCancellationService(scheduler, runtime.store, coordinator=coordinator,
            models=activity.models, tools=activity.tools, projection_policy=projection_policy)
        self.failure = RunFailureService(scheduler, runtime.store, coordinator=coordinator,
            models=activity.models, tools=activity.tools, projection_policy=projection_policy,
            validation=WorkspaceValidationPolicies(scheduler, runtime.store))
        self.finalizer = RunFinalizer(scheduler, runtime.ledger, runtime.store,
            verify_completion=coordinator.verify_completion_candidate, projection_policy=projection_policy,
            validation=self.failure.validation,
            settle_failed_validation=self.failure.settle_validation_failure)
        self.supervisor = RunSupervisor(activity, self.failure, identity,
            flush_interval=poll_interval, drain_timeout=drain_timeout)
        self._poll, self._drain_timeout = float(poll_interval), float(drain_timeout)
        self._task: asyncio.Task[RunDriverOutcome] | None = None
        self._turn_task: asyncio.Task[bool] | None = None
        self._cleanup: asyncio.Task[bool] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake = asyncio.Event()
        self._stopping = False
        self._outcome: RunDriverOutcome | None = None
        self.position: GraphPosition | None = None
        self.segment_id: str | None = None
        self.phase = "new"
        self._initial: dict[str, Any] | None = None

    def _fault(self) -> None:
        if self.scheduler.health.snapshot().status != "storage_fault":
            self.scheduler.health.storage_fault("RUN_DRIVER_STORAGE_UNAVAILABLE")

    def start(self) -> None:
        """Configure from the persisted profile before creating either task."""
        with self.scheduler.health.lifecycle.operation():
            if self._task is not None or self._stopping:
                raise AdmissionDenied("RUN_DRIVER_ALREADY_STARTED")
            loop = asyncio.get_running_loop()
            try:
                self.scheduler.require_ready()
                self.runtime.configure_from_run(self.identity, self.runs)
                self.activity.ledger.configure(self.identity)
                with self.scheduler.database.transaction() as tx:
                    run = self.cancellation.require_run(tx, self.identity)
                    if run["status"] != "running" or run["applied_input_seq"] != 0 or run["context_revision"] != 0:
                        raise AdmissionDenied("RUN_DRIVER_NEW_EXECUTION_REQUIRED")
                    trigger = run_intents.trigger_message(tx, self.identity.run_id)
                    if trigger is None:
                        raise AdmissionDenied("RUN_TRIGGER_REQUIRED")
                    self._initial = {"identity": asdict(self.identity), "trigger_ref": trigger[0],
                                     "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}
                self.scheduler.health.lifecycle.register_execution_owner(self)
                self.supervisor.start()
                self._loop = loop
                self._task = loop.create_task(self._run())
                self._task.add_done_callback(lambda task: None if task.cancelled() else task.exception())
            except (RunCreationError, IdempotencyConflict):
                raise
            except (StorageError, sqlite3.DatabaseError, ArtifactError):
                self._fault()
                raise

    @property
    def started(self) -> bool:
        return self._task is not None

    def shutdown_tasks(self, *, include_cleanup: bool) -> set[asyncio.Task[Any]]:
        tasks = set(self.supervisor.shutdown_tasks(include_cleanup=include_cleanup))
        tasks.update(task for task in (self._task, self._turn_task) if task is not None)
        if include_cleanup and self._cleanup is not None:
            tasks.add(self._cleanup)
        return tasks

    def settlement_tasks(self) -> set[asyncio.Task[Any]]:
        return {*self.cancellation.settlement_tasks(), *self.failure.settlement_tasks()}

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def notify(self) -> None:
        """Wake after a committed control/input command; polling is a fallback."""
        if self._loop is not None and not self._loop.is_closed():
            self._loop.call_soon_threadsafe(self._wake.set)

    def capture_idle(self) -> None:
        if any(task is not None and not task.done() for task in (self._turn_task, self._cleanup)):
            raise AdmissionDenied("CAPTURE_RUN_DRIVER_BUSY")

    def _require_loop(self) -> None:
        if self._task is None:
            raise AdmissionDenied("RUN_DRIVER_REQUIRED")
        if asyncio.get_running_loop() is not self._loop:
            raise AdmissionDenied("RUN_DRIVER_LOOP_CONFLICT")

    async def wait(self) -> RunDriverOutcome:
        self._require_loop()
        assert self._task is not None
        return await asyncio.shield(self._task)

    def _refuse(self, reason: str) -> None:
        self.phase = "refused"
        self._outcome = RunDriverOutcome("refused", reason, self.position)

    def _segment(self, operation: str, document: bytes | None = None) -> str:
        return "drive_" + sha256(canonical_bytes([asdict(self.identity), operation,
            encode_graph_document(self.position).decode() if self.position is not None else None,
            document.decode() if document is not None else None])).hexdigest()

    def _advanced(self, segment: str, position: GraphPosition) -> bool:
        if position == self.position:
            self._refuse("RUN_DRIVER_NO_CHECKPOINT_PROGRESS")
            return False
        self.position, self.segment_id = position, segment
        return True

    def _state(self) -> dict[str, Any]:
        with self.scheduler.database.transaction() as tx:
            return dict(self.failure.require_run(tx, self.identity))

    def _cancel_command(self) -> str:
        with self.scheduler.database.transaction() as tx:
            rows = run_repository.cancel_receipts(tx, self.identity.run_id)
            for row in rows:
                body = loads(row["response_body"])
                if body.get("identity") == asdict(self.identity) and body.get("status") == "cancelling":
                    return str(row["idempotency_key"])
        raise AdmissionDenied("CANCELLATION_INTENT_REQUIRED")

    async def _step(self) -> bool:
        health = self.scheduler.health.snapshot()
        if health.status != "healthy":
            self._refuse("BACKEND_NOT_READY")
            return False
        if health.maintenance_reasons:
            self.phase = "maintenance"
            return False
        run = self._state()
        if run["status"] in _TERMINAL:
            self.phase = "terminal"
            status: Literal["succeeded", "failed", "cancelled"] = run["status"]
            self._outcome = RunDriverOutcome(status, run["stop_reason"], self.position)
            return False
        self.scheduler.require_ready()
        if run["cancel_requested_at"] is not None:
            self.phase = "cancelling"
            await self.cancellation.settle_cancel(self.identity, command_id=self._cancel_command(), timeout=self._drain_timeout)
            return True
        if run["stop_reason"] is not None:
            if run["stop_reason"] in {"CONTEXT_LIMIT_EXCEEDED", "RUN_ACTIVE_TIME_EXCEEDED",
                                      "RUN_DEADLINE_EXCEEDED", "MODEL_LOOP_LIMIT_REACHED"}:
                self.phase = "failing"
                await self.failure.settle_failure(self.identity, timeout=self._drain_timeout)
                return True
            self._refuse(run["stop_reason"])
            return False
        if run["status"] in {"recovering", "recovery_required"}:
            self._refuse("RUN_RECOVERY_REQUIRED")
            return False
        with self.scheduler.database.transaction() as tx:
            limits = read_run_limits(tx, self.identity.run_id)
        if limits.deadline_exceeded(self.scheduler.clock()):
            self.failure.request_deadline_failure(self.identity)
            return True
        if self.position is not None and self.position.kind == "human_wait":
            if len(self.position.waits) != 1:
                self._refuse("RUN_DRIVER_WAIT_AMBIGUOUS")
                return False
            self.runtime.tools.human.reconcile_control(self.identity, self.position.waits[0].binding)
            run = self._state()
        if run["pause_status"] != "active":
            self.phase = "paused"
            if run["pause_status"] == "requested":
                await self.pause.confirm_pause(self.identity, expected_pause_generation=run["pause_generation"],
                                               timeout=self._drain_timeout)
            return False
        self.phase = "running"
        if self.position is None:
            assert self._initial is not None
            segment = self._segment("start")
            return self._advanced(segment, await self.coordinator.start(self.identity, segment, self._initial))
        position = self.position
        if position.kind == "human_wait":
            binding = position.waits[0].binding
            try:
                intent = self.runtime.tools.human.pending_intent(self.identity, binding)
            except AdmissionDenied as error:
                if error.code != "WAIT_INTENT_UNAVAILABLE":
                    raise
                self.phase = "human_wait"
                return False
            segment = self._segment("resume", encode_graph_document(intent))
            return self._advanced(segment, await self.coordinator.resume(position, segment, intent))
        if position.next_nodes in {("loop_limit_gate",), ("compaction_limit",), ("successor_limit",),
                                   ("fallback_limit",)}:
            version = (self.identity.graph_version, self.identity.state_schema_version)
            gates = {"loop_limit_gate"} if version == (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION) else set()
            if version in ADOPTED_SUCCESSOR_GRAPHS:
                gates.update({"loop_limit_gate", "compaction_limit", "successor_limit"})
            if version == (FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION):
                gates.add("fallback_limit")
            if position.next_nodes[0] not in gates:
                self._refuse("RUN_DRIVER_LOOP_LIMIT_GRAPH_REQUIRED")
                return False
            self.phase = "loop_limit"
            await self.failure.request_loop_failure(position)
            return True
        if self.compaction is not None:
            await self.compaction.before_advance(position)
        facts = await self.coordinator.inspect_stopped_boundary(position)
        if facts.control_status == "unverified":
            self._refuse("RUN_DRIVER_CONTROL_UNVERIFIED")
            return False
        if facts.control_status == "verified" and facts.control_reason not in {"ready", "pending", "paused"}:
            self._refuse(facts.control_reason or "RUN_DRIVER_CONTROL_UNVERIFIED")
            return False
        if position.kind == "completion_candidate":
            if facts.completion_candidate_ref is None or self.segment_id is None:
                self._refuse("RUN_DRIVER_COMPLETION_UNVERIFIED")
                return False
            await self.finalizer.complete(self.identity, segment_id=self.segment_id,
                                          candidate_id=facts.completion_candidate_ref)
            return True
        if facts.model_retry is not None:
            retry = facts.model_retry
            ready = (self.runtime.model_retries.should_advance(position, retry.step, retry.outcome)
                     if self.identity.graph_version in {
                         CONTROLLED_RUN_GRAPH_VERSION, LOGICAL_RUN_GRAPH_VERSION,
                         ADOPTED_GRAPH_VERSION, FALLBACK_GRAPH_VERSION} else
                     self.runtime.gateway.retry_ready(self.identity, retry.step, retry.outcome))
            if not ready:
                self.phase = "retry_wait"
                return False
        if position.next_nodes == ("input_sync",):
            batch = self.runtime.inputs.prepare_application(self.identity, position)
            if batch is not None:
                segment = self._segment("apply_inputs", encode_graph_document(batch))
                return self._advanced(segment, await self.coordinator.apply_inputs(position, segment, batch))
        segment = self._segment("advance")
        return self._advanced(segment, await self.coordinator.advance(position, segment))

    async def _turn(self) -> bool:
        try:
            return await self._handled_step()
        except (RunCreationError, IdempotencyConflict):
            raise
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self._fault()
            raise

    async def _handled_step(self) -> bool:
        try:
            return await self._step()
        except ContextError as error:
            if error.code != "CONTEXT_LIMIT_EXCEEDED":
                raise
            self.failure.request_failure(self.identity)
            return True
        except AdmissionDenied as error:
            if error.code in _PASSIVE:
                return False
            health = self.scheduler.health.snapshot()
            if error.code == "BACKEND_NOT_READY" and health.status == "healthy" and health.maintenance_reasons:
                self.phase = "maintenance"
                return False
            if health.status != "healthy":
                self._refuse(error.code)
                return False
            run = self._state()
            if run["status"] in _TERMINAL or run["cancel_requested_at"] is not None or run["stop_reason"] is not None:
                return True
            if run["pause_status"] != "active" and error.code in {"RUN_NOT_READY", "RUN_PAUSED"}:
                self.phase = "paused"
            else:
                self._refuse(error.code)
            return False

    async def _run(self) -> RunDriverOutcome:
        try:
            with self.scheduler.database.read_session(), self.scheduler.database.write_session():
                while not self._stopping and self._outcome is None:
                    self._wake.clear()
                    progressed = False
                    try:
                        self._turn_task = self.scheduler.health.lifecycle.spawn(self._turn)
                        progressed = await asyncio.shield(self._turn_task)
                    except AdmissionDenied as error:
                        if error.code != "LIFECYCLE_INGRESS_CLOSED":
                            raise
                        self.phase = "maintenance"
                    finally:
                        # Loop cancellation can win even when its turn has already failed.
                        if (self._turn_task is not None and self._turn_task.done()
                                and not self._turn_task.cancelled() and self._turn_task.exception() is None):
                            self._turn_task = None
                    if self._outcome is None and not self._stopping:
                        if progressed:
                            await asyncio.sleep(0)
                        else:
                            try:
                                async with asyncio.timeout(self._poll):
                                    await self._wake.wait()
                            except TimeoutError:
                                pass
                if self._outcome is None:
                    self.phase = "stopped"
                    self._outcome = RunDriverOutcome("stopped", None, self.position)
                return self._outcome
        except (RunCreationError, IdempotencyConflict):
            self.failure.signal_stop(self.identity)
            raise
        except (StorageError, sqlite3.DatabaseError, ArtifactError):
            self._fault()
            raise
        except BaseException:
            self.failure.signal_stop(self.identity)
            raise

    async def stop_and_drain(self, *, timeout: float = 5.0) -> bool:
        self._require_loop()
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Run driver drain timeout must be in (0, 60]")
        with self.scheduler.health.lifecycle.operation():
            self._stopping = True
            self.failure.signal_stop(self.identity)
            self.notify()
            if self._cleanup is None or self._cleanup.done():
                self._cleanup = self.scheduler.health.lifecycle.spawn(lambda: self._drain(float(timeout)))
            return await asyncio.shield(self._cleanup)

    async def _drain(self, timeout: float) -> bool:
        expires = asyncio.get_running_loop().time() + timeout
        drained = await self.supervisor.stop_and_drain(timeout=timeout)
        assert self._task is not None
        # A stopped loop's historical outcome is not its execution retirement.
        # Join any original shielded turn even when the loop itself was cancelled.
        for task in (self._turn_task, self._task):
            if task is None:
                continue
            _, pending = await asyncio.wait({task}, timeout=max(0.0, expires - asyncio.get_running_loop().time()))
            if pending:
                return False
            if not task.cancelled():
                error = task.exception()
                if (isinstance(error, (StorageError, sqlite3.DatabaseError, ArtifactError))
                        and not isinstance(error, (RunCreationError, IdempotencyConflict))):
                    self._fault()
                    raise error
        return drained
