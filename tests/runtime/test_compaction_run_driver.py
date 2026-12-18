"""Retained turns over original stopped compaction records; no profile switch."""

import asyncio
from threading import Event
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.agent.role_preparation import StoppedRolePreparationReader
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.compaction_context import CompactionContextService
from devflow.runtime.compaction_driver import CompactionRunBoundary
from devflow.runtime.compaction_model import ActiveCompactionPreparation
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.runtime.run_driver import RunDriver
from devflow.runtime.runs import RunService
from devflow.runtime.stopped_compaction import StoppedCompactionPreparation
from tests.runtime import test_logical_preparation as logical_support
from tests.runtime.test_successor_execution import SuccessorExecutionFixture


class _PumpFixture(SuccessorExecutionFixture):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "compactor.sqlite3"))
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory, human=self.human,
            inputs=self.runtime.inputs, role_preparation_reader=StoppedRolePreparationReader,
            loop_limit_reader=StoppedModelLoopReader)
        self.active = ActiveCompactionPreparation(self.coordinator, self.runtime)
        self.service = RunService(self.db, self.catalog_manager.metadata,
            observe_root=self.service._observe_root, health=self.health)
        self.gateway._checkpoint = self.coordinator.verify_prepared_step
        self.runtime.model_retries = self.retries
        self.timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: 100_000_000_000)
        self.activity = RunActivityService(self.scheduler, self.timer, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway)
        self.boundary = CompactionRunBoundary(self.coordinator, self.runtime)
        self.pump = RunDriver(self.runtime, self.service, self.activity, self.identity,
            projection_policy=self.display.policy, poll_interval=0.05, drain_timeout=20,
            compaction=self.boundary)
        self.contexts = CompactionContextService(self.runtime)
        self.preparation = StoppedCompactionPreparation(self.coordinator, self.contexts)
        self.selected = False
        self.final_summary = False
        self.pause_ready = False
        before_advance = self.boundary.before_advance

        async def select_original(position):
            self.position = position
            if position.next_nodes == ("compaction_route",) and not self.selected:
                if self.final_summary:
                    previous = logical_support.LogicalPreparationTests.role_request(self, "original_previous_step")
                    await self.runtime.prepare_logical_model_step(self.identity, previous)
                # Reuse response setup; only the original pump advances the graph.
                with patch.object(self, "at_child", return_value=None):
                    await self.prepare_summary()
                self.selected = True
            if position.next_nodes == ("compaction_ready",) and self.pause_ready:
                self.pause_ready = False
                self.scheduler.set_pause(PauseCommand(self.identity.run_id, 0, "pause_ready", "pause"))
                raise AdmissionDenied("RUN_PAUSED")
            await before_advance(position)

        self.enterContext(patch.object(self.boundary, "before_advance", side_effect=select_original))

    async def asyncTearDown(self):
        await self.close_pump()

    def start_pump(self):
        def configured(identity, runs):
            # The existing SQL-created fixture has no published state11 profile.
            self.assertEqual(identity, self.identity)
            self.assertIs(runs, self.service)
            with self.db.transaction() as tx:
                for role in ("planner", "actor", "evaluator", "reporter"):
                    self.runtime._settings(tx, identity, role)

        with patch.object(self.runtime, "configure_from_run", side_effect=configured):
            self.pump.start()

    async def close_pump(self):
        if self.pump._task is not None:
            self.assertTrue(await self.pump.stop_and_drain(timeout=60))

    async def until(self, predicate):
        async with asyncio.timeout(180):
            while not predicate():
                if self.pump._task.done():
                    reader = self.coordinator._runs[self.identity].reader
                    details = None if reader is None else {
                        "operation_done": reader.operation.done(),
                        "cleanup_done": reader.cleanup is not None and reader.cleanup.done(),
                        "checkpoint_id": reader.checkpoint_id, "proof": reader.proof}
                    self.fail(f"Original compaction pump ended early: {self.pump._task.result()}; {details}")
                self.assert_not_waiting_for_fixture_clock()
                await asyncio.sleep(0.01)

    def assert_not_waiting_for_fixture_clock(self):
        if self.pump.phase == "retry_wait":
            with self.db.snapshot() as connection:
                attempts = [tuple(row) for row in connection.execute(
                    "SELECT status,error_code,retry_at FROM model_attempts WHERE run_id=?",
                    (self.identity.run_id,))]
            self.fail(f"Unexpected retry at the fixed fixture clock: {attempts}")

    async def outcome(self, timeout):
        try:
            async with asyncio.timeout(timeout):
                while not self.pump._task.done():
                    self.assert_not_waiting_for_fixture_clock()
                    await asyncio.sleep(0.01)
            return await self.pump.wait()
        except TimeoutError:
            self.fail(f"Original pump did not finish: phase={self.pump.phase}, position={self.pump.position}, "
                      f"status={self.run_row()['status']}, stop_reason={self.run_row()['stop_reason']}")

    def run_row(self):
        with self.db.snapshot() as connection:
            return dict(connection.execute("SELECT * FROM runs WHERE id=?", (self.identity.run_id,)).fetchone())


class CompactionRunDriverTests(_PumpFixture, unittest.IsolatedAsyncioTestCase):
    async def test_ready_pause_then_original_pump_adopts_sends_and_cancels_once(self):
        self.pause_ready = True
        advance = self.coordinator.advance

        async def pause_after_candidate(*args, **kwargs):
            position = await advance(*args, **kwargs)
            with self.db.snapshot() as connection:
                candidate = connection.execute("SELECT 1 FROM agent_decisions WHERE run_id=?",
                    (self.identity.run_id,)).fetchone()
            if candidate is not None:
                self.scheduler.set_pause(PauseCommand(self.identity.run_id, 2, "pause_candidate", "pause"))
            return position

        with patch.object(self.coordinator, "advance", side_effect=pause_after_candidate):
            self.start_pump()
            original_task = self.pump._task
            await self.until(lambda: self.pump.phase == "paused" and self.run_row()["pause_status"] == "paused")
            initial = self.pump.position
            self.assertEqual(initial.next_nodes, ("compaction_ready",))
            self.assertEqual(self.rows("compaction_ready")["compaction_ready"], [])
            entered, release = Event(), Event()
            register = self.boundary.ready._register

            def blocked(proof):
                entered.set()
                if not release.wait(30):
                    raise AssertionError("Original ready publication was not released")
                return register(proof)

            with patch.object(self.boundary.ready, "_register", side_effect=blocked):
                self.scheduler.set_pause(PauseCommand(self.identity.run_id, 1, "continue_ready", "continue"))
                self.pump.notify()
                try:
                    await self.until(entered.is_set)
                    passive = asyncio.create_task(self.pump.wait())
                    await asyncio.sleep(0)
                    passive.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await passive
                    self.assertFalse(original_task.done())
                    self.assertFalse(self.pump._turn_task.done())
                    with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_RUN_DRIVER_BUSY"):
                        self.pump.capture_idle()
                    self.assertEqual(self.rows("compaction_adoptions")["compaction_adoptions"], [])
                finally:
                    release.set()
            await self.until(lambda: self.pump.phase == "paused" and self.run_row()["pause_status"] == "paused"
                             and self.run_row()["pause_generation"] == 3)
        self.assertIs(self.pump._task, original_task)
        self.assertEqual([role for role, _ in self.requests], ["compactor", "planner"])
        self.assertEqual(len(self.rows("compaction_ready")["compaction_ready"]), 1)
        self.assertEqual(len(self.rows("compaction_successors")["compaction_successors"]), 1)
        self.assertEqual(len(self.rows("compaction_adoptions")["compaction_adoptions"]), 1)
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        command = self.pump.cancellation.request_cancel(self.identity,
            expected_run_version=self.run_row()["version"], idempotency_key="cancel_original_successor")
        self.pump.notify()
        outcome = await self.outcome(60)
        self.assertEqual((outcome.status, outcome.reason), ("cancelled", None))
        self.assertTrue(command)
        self.assertEqual(self.rows("workspace_claims")["workspace_claims"], [])
        self.assertEqual([item.closes for item in self.transports], [1, 1])
        with self.db.snapshot() as connection:
            finished = connection.execute("SELECT payload FROM run_events WHERE run_id=? AND type='run.finished'",
                (self.identity.run_id,)).fetchall()
        self.assertEqual(len(finished), 1)
        self.assertEqual(loads(finished[0][0])["validation_status"], "not_run")

    async def test_last_summary_slot_retires_at_original_successor_limit(self):
        self.final_summary = True
        self.start_pump()
        outcome = await self.outcome(180)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        self.assertEqual(outcome.position.next_nodes, ("successor_limit",))
        self.assertEqual(self.rows("compaction_adoptions")["compaction_adoptions"], [])
        self.assertEqual([role for role, _ in self.requests], ["compactor"])
        self.assertEqual(self.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(self.rows("workspace_claims")["workspace_claims"], [])
        finished = self.rows("run_events")["run_events"]
        with self.db.snapshot() as connection:
            events = connection.execute("SELECT payload FROM run_events WHERE run_id=? AND type='run.finished'",
                (self.identity.run_id,)).fetchall()
        self.assertEqual(len(events), 1)
        self.assertEqual(loads(events[0][0])["validation_status"], "not_run")
        self.assertEqual(await self.pump.wait(), outcome)
        self.assertEqual(self.rows("run_events")["run_events"], finished)


class NoBenefitRunDriverTests(_PumpFixture, unittest.IsolatedAsyncioTestCase):
    history_padding = ""

    async def test_no_benefit_retains_ready_without_repeating_summary_or_advancing(self):
        self.start_pump()
        outcome = await self.outcome(120)
        self.assertEqual((outcome.status, outcome.reason), ("refused", "COMPACTION_REPLACEMENT_NOT_USEFUL"))
        self.assertEqual(outcome.position, self.position)
        self.assertEqual(outcome.position.next_nodes, ("compaction_ready",))
        self.assertEqual(len(self.rows("compaction_ready")["compaction_ready"]), 1)
        self.assertEqual(self.rows("compaction_successors")["compaction_successors"], [])
        self.assertEqual([role for role, _ in self.requests], ["compactor"])
        self.assertEqual(self.run_row()["status"], "running")
        self.assertEqual(self.health.snapshot().status, "healthy")


if __name__ == "__main__":
    unittest.main()
