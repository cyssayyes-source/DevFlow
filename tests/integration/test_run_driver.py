"""Actual same-owner RunDriver over persisted profiles, two SQLite stores and SDK HTTP."""

import asyncio
from datetime import datetime, timedelta
import os
import time
import unittest

import httpx

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.run_graph import compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.runs.control import PauseCommand
from devflow.runtime.run_driver import RunDriver
from tests.integration import test_profiled_agent as profiled
from tests.models import test_owned_graph_stop as stream_fixture
from tests.runtime import test_agent_runtime as agent_fixture


@unittest.skipUnless(os.name == "nt", "Uses an actual Windows workspace")
class RunDriverTests(agent_fixture.AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    setUp = profiled.ProfiledAgentTests.setUp
    run_service = profiled.ProfiledAgentTests.run_service
    rows = profiled.ProfiledAgentTests.rows
    facts = profiled.ProfiledAgentTests.facts

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.scheduler.clock = lambda: self.now
        self.gateway.clock = lambda: self.now
        self.gateway._jitter = lambda: 0.0
        self.limit_first = False
        self.block_first = False
        self.http_cancelled = False
        self.http_entered = asyncio.Event()
        self.http_release = asyncio.Event()
        self.graph_drivers = []
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "run_driver.sqlite3"))
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory,
            human=self.human, inputs=self.runtime.inputs)
        self.gateway._checkpoint = self.coordinator.verify_prepared_step
        self.active_ns = None
        self.timer = RunActiveTime(self.scheduler, monotonic_ns=lambda:
            time.monotonic_ns() if self.active_ns is None else self.active_ns)
        self.activity = RunActivityService(self.scheduler, self.timer, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway)
        self.pump = RunDriver(self.runtime, self.service, self.activity, self.identity,
            projection_policy=ApprovalRedactionPolicy("run_driver_test_v1", 1),
            poll_interval=0.05, drain_timeout=2)
        self.addAsyncCleanup(self.drain_pump)
        self.addCleanup(self.http_release.set)

    def http_transport(self, spec):
        async def handle(request):
            if self.block_first and not self.http_entered.is_set():
                self.http_entered.set()
                try:
                    await self.http_release.wait()
                except asyncio.CancelledError:
                    self.http_cancelled = True
                    raise
            return self.response(spec, request)

        transport = stream_fixture.CountedTransport(handle)
        self.transports.append(transport)
        return transport

    def response(self, spec, request):
        if self.limit_first and not self.requests:
            self.requests.append((spec.document()["role"], request))
            return httpx.Response(429, json={"error": {"message": "Offline fixture rate limit"}})
        return super().response(spec, request)

    def driver_factory(self, identity):
        self.driver = DurableGraphAdapter(compile_run_graph(self.runtime, self.saver, max_tool_calls=1),
            self.saver, identity)
        self.graph_drivers.append(self.driver)
        return self.driver

    async def drain_pump(self):
        self.http_release.set()
        errors = []
        expires = asyncio.get_running_loop().time() + 180
        try:
            if self.pump._task is not None:
                while True:
                    remaining = expires - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        if not errors:
                            errors.append(AssertionError("Original Run driver exceeded the test cleanup deadline"))
                        # A diagnostic deadline cannot release a live writer's storage lease.
                        remaining = 60
                    if await self.pump.stop_and_drain(timeout=min(60, remaining)):
                        break
        except Exception as error:
            errors.append(error)
        # Attempt every original owner before the fixture closes its saver and lease.
        for driver in self.graph_drivers:
            try:
                drained = await driver.stop_and_drain(timeout=5)
                self.assertTrue(drained.driver_stopped and drained.writers_stopped)
            except Exception as error:
                errors.append(error)
        try:
            self.assertTrue(await self.coordinator.drain_cleanup())
        except Exception as error:
            errors.append(error)
        if errors:
            raise ExceptionGroup("Original Run driver cleanup failed", errors)

    async def until(self, predicate):
        async with asyncio.timeout(300):
            while not predicate():
                if self.pump._task.done():
                    self.fail(f"Run driver ended before observation: {self.pump._task.result()}")
                await asyncio.sleep(0.01)

    async def checkpoints(self):
        return {table: await self.saver.conn.execute_fetchall("SELECT * FROM " + table + " ORDER BY rowid")
                for table in ("checkpoints", "writes")}

    def assert_success(self, *, attempts=4, steps=4):
        self.assertEqual(self.service.get(self.run["id"])["status"], "succeeded")
        completed = self.rows("model_attempts")
        self.assertEqual(len(completed), attempts)
        self.assertTrue(all(row["local_retirement_ref"] is not None for row in completed))
        stored_steps = self.rows("model_steps")
        self.assertEqual(len(stored_steps), steps)
        self.assertTrue(all(row["accepted_attempt_id"] is not None for row in stored_steps))
        self.assertEqual(len(self.rows("agent_completion_candidates")), 1)
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertTrue(all(row["status"] == "settled" for row in self.rows("graph_segments")))
        messages = [row for row in self.rows("messages") if row["usage_class"] == "run_result"]
        self.assertEqual(len(messages), 1)
        self.assertEqual(self.service.get(self.run["id"])["result_message_id"], messages[0]["id"])
        self.assertEqual(self.store.read_projection(messages[0]["content_ref"], run_id=self.run["id"]),
                         b"Requirement explained.")
        finished = [row for row in self.rows("run_events") if row["type"] == "run.finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual(loads(finished[0]["payload"])["validation_status"], "not_run")
        self.assertEqual(self.rows("tool_calls"), [])
        self.assertEqual(self.service.get(self.legacy_run["id"])["status"], "running")

    async def test_background_driver_finishes_four_roles_with_unique_formal_result(self):
        self.pump.start()
        outcome = await asyncio.wait_for(self.pump.wait(), 300)
        self.assertEqual((outcome.status, outcome.reason), ("succeeded", None))
        self.assertEqual(outcome.position.kind, "completion_candidate")
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor", "evaluator", "reporter"])
        self.assertEqual((len(self.transports), len(self.credential_reads)), (4, 4))
        self.assert_success()
        await asyncio.wait_for(self.pump.supervisor.wait(), 10)
        before = self.facts()
        self.assertEqual(await self.pump.wait(), outcome)
        self.assertEqual(self.facts(), before)

    async def test_answered_paused_question_resumes_original_wait_after_continue(self):
        # This case checks wait ownership, not host-load-dependent active exhaustion.
        self.active_ns = 0
        self.question_before_plan = True
        self.pump.start()
        await self.until(lambda: self.pump.phase == "human_wait")
        position = self.pump.position
        self.assertEqual(position.kind, "human_wait")
        binding = position.waits[0].binding
        self.assertTrue(position.waits[0].checkpoint_namespace)
        self.assertEqual(self.service.get(self.run["id"])["status"], "waiting_input")
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
            idempotency_key="driver-pause", action="pause"))
        self.pump.notify()
        await self.until(lambda: self.service.get(self.run["id"])["pause_status"] == "paused")
        question = self.human.get(self.identity, binding)
        answer = self.human.answer(self.identity, binding, {
            "question_revision": binding.revision, "expected_question_version": question["version"],
            "disposition": "submitted", "values": {"target": "Original target"},
        }, idempotency_key="driver-answer")
        self.assertEqual(answer["input"]["status"], "received")
        intent = self.human.pending_intent(self.identity, binding)
        parked = await self.checkpoints()
        self.pump.notify()
        await asyncio.sleep(0.15)
        self.assertEqual(self.pump.position, position)
        self.assertEqual(await self.checkpoints(), parked)
        self.assertEqual(self.human.pending_intent(self.identity, binding), intent)
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.pump._task.done())
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1,
            idempotency_key="driver-continue", action="continue"))
        self.pump.notify()
        outcome = await asyncio.wait_for(self.pump.wait(), 480)
        self.assertEqual((outcome.status, outcome.reason), ("succeeded", None), repr(outcome))
        self.assert_success(attempts=5, steps=5)
        self.assertEqual([role for role, _ in self.requests], ["planner", "planner", "actor", "evaluator", "reporter"])
        with self.db.snapshot() as connection:
            intents = [dict(row) for row in connection.execute(
                "SELECT i.* FROM question_resume_intents i JOIN questions q ON q.id=i.question_id "
                "WHERE q.run_id=?", (self.run["id"],))]
        self.assertEqual(len(intents), 1)
        self.assertEqual(intents[0]["status"], "settled")
        entries = [row for row in self.rows("run_input_entries") if row["kind"] == "answer"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["status"], "applied")
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT received_input_seq,applied_input_seq FROM runs WHERE id=?",
                (self.run["id"],)).fetchone()
        self.assertEqual(tuple(run), (1, 1))

    async def test_retry_wait_polls_without_graph_writes_and_dispatches_only_at_original_due(self):
        self.limit_first = True
        self.pump.start()
        await self.until(lambda: self.pump.phase == "retry_wait")
        original_position = self.pump.position
        original_attempts = self.rows("model_attempts")
        self.assertEqual(len(original_attempts), 1)
        first = original_attempts[0]
        self.assertEqual((first["status"], first["error_code"]), ("failed", "MODEL_RATE_LIMITED"))
        self.assertIsNotNone(first["local_retirement_ref"])
        due = datetime.fromisoformat(first["retry_at"].replace("Z", "+00:00"))
        self.now = due - timedelta(microseconds=1)
        original_segments = self.rows("graph_segments")
        original_checkpoints = await self.checkpoints()
        self.pump.notify()
        await asyncio.sleep(0.2)
        self.assertEqual(self.pump.position, original_position)
        self.assertEqual(self.rows("graph_segments"), original_segments)
        self.assertEqual(await self.checkpoints(), original_checkpoints)
        self.assertEqual(self.rows("model_attempts"), original_attempts)
        self.assertEqual((len(self.requests), len(self.transports), len(self.credential_reads)), (1, 1, 1))
        self.now = due
        self.pump.notify()
        outcome = await asyncio.wait_for(self.pump.wait(), 300)
        self.assertEqual((outcome.status, outcome.reason), ("succeeded", None))
        self.assert_success(attempts=5)
        attempts = self.rows("model_attempts")
        self.assertEqual(attempts[0], first)
        self.assertEqual(attempts[1]["model_step_id"], first["model_step_id"])
        self.assertEqual(attempts[1]["attempt_no"], 2)
        self.assertEqual(self.requests[0][1].content, self.requests[1][1].content)
        self.assertEqual([transport.close_count for transport in self.transports], [1] * 5)

    async def test_cancelled_passive_wait_preserves_original_sdk_and_driver(self):
        self.block_first = True
        self.pump.start()
        await asyncio.wait_for(self.http_entered.wait(), 60)
        original_task = self.pump._task
        original_owner = self.pump.supervisor._task
        original_attempts = self.rows("model_attempts")
        self.assertEqual(len(original_attempts), 1)
        self.assertEqual(original_attempts[0]["status"], "requesting")
        waiter = asyncio.create_task(self.pump.wait())
        await asyncio.sleep(0)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertIs(self.pump._task, original_task)
        self.assertIs(self.pump.supervisor._task, original_owner)
        self.assertFalse(original_task.done())
        self.assertFalse(original_owner.done())
        self.assertFalse(self.http_cancelled)
        self.assertEqual(self.rows("model_attempts"), original_attempts)
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        self.assertEqual(self.transports[0].close_count, 0)
        self.http_release.set()
        outcome = await asyncio.wait_for(self.pump.wait(), 300)
        self.assertEqual((outcome.status, outcome.reason), ("succeeded", None))
        self.assert_success()
        self.assertFalse(self.http_cancelled)
        self.assertEqual(self.rows("model_attempts")[0]["id"], original_attempts[0]["id"])
        self.assertEqual([transport.close_count for transport in self.transports], [1] * 4)


if __name__ == "__main__":
    unittest.main()
