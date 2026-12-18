"""Retained driver consumes the original loop gate; creation stays a SQL fixture."""

import asyncio
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelOutcome
from devflow.runtime.ports.control import PauseCommand
from devflow.runtime.run_driver import RunDriver
from devflow.runtime.runs import RunService
from tests.runtime import test_attempt_agent_runtime as support


setUpModule = support.setUpModule


class LoopRunDriverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = support.AttemptAgentRuntimeTests()
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        f.setUp()
        f.service = RunService(f.db, f.catalog_manager.metadata,
            observe_root=f.service._observe_root, health=f.health)
        self.f, self.now = f, 100_000_000_000

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        f = self.f
        context = open_checkpoint_store(f.path)
        f.saver = await context.__aenter__()
        self.addAsyncCleanup(context.__aexit__, None, None, None)
        f.coordinator = GraphCoordinator(f.scheduler, f.driver_factory, human=f.human,
            inputs=f.runtime.inputs, loop_limit_reader=StoppedModelLoopReader)
        f.gateway._checkpoint = f.coordinator.verify_prepared_step
        self.timer = RunActiveTime(f.scheduler, monotonic_ns=lambda: self.now)
        self.activity = RunActivityService(f.scheduler, self.timer, coordinator=f.coordinator,
            models=f.gateway, tools=f.tool_gateway)
        self.pump = RunDriver(f.runtime, f.service, self.activity, f.identity,
            projection_policy=f.display.policy, poll_interval=0.2, drain_timeout=20)
        self.addAsyncCleanup(self.cleanup)

    async def cleanup(self):
        if self.pump._task is not None:
            self.assertTrue(await self.pump.stop_and_drain(timeout=60))
        await self.f.close_graph()

    def start(self):
        f = self.f

        def configured(identity, runs):
            # No production loop-only FrozenRunProfile/creation is claimed.
            self.assertIs(runs, f.service)
            self.assertEqual(identity, f.identity)
            with f.db.transaction() as tx:
                for role in ("planner", "actor", "evaluator", "reporter"):
                    f.runtime._settings(tx, identity, role)

        with patch.object(f.runtime, "configure_from_run", side_effect=configured):
            self.pump.start()

    async def until(self, predicate):
        async with asyncio.timeout(60):
            while not predicate():
                if self.pump._task.done():
                    self.fail(f"Driver ended before observation: {self.pump._task.result()}")
                await asyncio.sleep(0.01)

    async def unsent(self, identity, step):
        await self.f.coordinator.verify_prepared_step(identity, step)
        return ModelOutcome(step.model_step_id, "stale", error_code="FIXTURE_UNSENT_STALE")

    async def test_original_loop_reaches_limit_and_retires_two_actual_requests(self):
        f = self.f
        self.start()
        original, watch = self.pump._task, self.pump.supervisor._task
        outcome = await asyncio.wait_for(self.pump.wait(), 180)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        self.assertEqual(outcome.position.next_nodes, ("loop_limit_gate",))
        self.assertIs(self.pump._task, original)
        self.assertIs(self.pump.supervisor._task, watch)
        await asyncio.wait_for(self.pump.supervisor.wait(), 5)
        self.assertEqual([role for role, _ in f.requests], ["planner", "actor"])
        self.assertEqual((len(f.credential_reads), len(f.rows("model_attempts"))), (2, 2))
        self.assertTrue(all(row["local_retirement_ref"] for row in f.rows("model_attempts")))
        self.assertEqual(f.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(f.accounting()["consumed"]["tokens"], 40)
        self.assertEqual(f.rows("workspace_claims"), [])
        events = [row for row in f.rows("run_events") if row["type"] == "run.finished"]
        self.assertEqual(len(events), 1)
        self.assertEqual(loads(events[0]["payload"])["validation_status"], "not_run")
        before = f.rows("run_events"), f.rows("command_receipts"), await f.checkpoint_rows()
        self.assertEqual(await self.pump.wait(), outcome)
        self.assertEqual((f.rows("run_events"), f.rows("command_receipts"), await f.checkpoint_rows()), before)

    async def test_pause_at_limit_keeps_original_gate_until_continue_without_deadline(self):
        f = self.f
        self.start_paused_at_limit = False
        original = f.coordinator.advance

        async def pause_at_limit(*args, **kwargs):
            position = await original(*args, **kwargs)
            if position.next_nodes == ("loop_limit_gate",) and not self.start_paused_at_limit:
                self.start_paused_at_limit = True
                f.scheduler.set_pause(PauseCommand(f.identity.run_id, 0, "pause_limit", "pause"))
            return position

        with patch.object(f.runtime, "request_model_once", side_effect=self.unsent), \
                patch.object(f.coordinator, "advance", side_effect=pause_at_limit):
            self.start()
            await self.until(lambda: self.pump.phase == "paused" and f.rows("runs")[-1]["pause_status"] == "paused")
            position = self.pump.position
            self.assertEqual(position.next_nodes, ("loop_limit_gate",))
            before = await f.checkpoint_rows()
            f.scheduler.clock = lambda: datetime(2040, 1, 1, tzinfo=timezone.utc)
            self.now += 1_000_000_000_000
            self.pump.notify()
            await asyncio.sleep(0.3)
            self.assertFalse(self.pump._task.done())
            self.assertEqual(await f.checkpoint_rows(), before)
            self.assertFalse(any(row["scope"] == "failure:loop" for row in f.rows("command_receipts")))
            f.scheduler.set_pause(PauseCommand(f.identity.run_id, 1, "continue_limit", "continue"))
            self.pump.notify()
            outcome = await asyncio.wait_for(self.pump.wait(), 30)
        self.assertEqual((outcome.status, outcome.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        self.assertEqual(outcome.position, position)
        self.assertEqual(await f.checkpoint_rows(), before)
        self.assertEqual((f.requests, f.credential_reads), ([], []))
        self.assertEqual(f.accounting()["consumed"]["active_seconds"], 0)

    async def test_missing_reader_refuses_without_advancing_or_releasing_claim(self):
        f = self.f
        f.coordinator._loop_limit_reader = None
        with patch.object(f.runtime, "request_model_once", side_effect=self.unsent):
            self.start()
            outcome = await asyncio.wait_for(self.pump.wait(), 90)
        self.assertEqual((outcome.status, outcome.reason), ("refused", "GRAPH_LOOP_LIMIT_READER_REQUIRED"))
        self.assertEqual(outcome.position.next_nodes, ("loop_limit_gate",))
        self.assertEqual(f.health.snapshot().status, "healthy")
        self.assertEqual(len(f.rows("workspace_claims")), 1)
        self.assertFalse(any(row["type"] == "run.finished" for row in f.rows("run_events")))
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_INTENT_REQUIRED"):
            await self.pump.failure.settle_failure(f.identity)
        self.assertEqual((f.requests, f.credential_reads), ([], []))
