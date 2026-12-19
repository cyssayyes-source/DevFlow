"""One clock across actual root, SDK, verified waits and terminal disposition."""

import asyncio
from dataclasses import asdict
import unittest
from unittest.mock import patch

import httpx

from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.models import ModelGateway
from devflow.runtime.pause import RunPauseService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from tests.runtime.test_agent_runtime import AgentRuntimeFixture
from tests.integration.test_readonly_gateway import GatewayFixture
from devflow.tools.executor import ToolExecutor
from devflow.tools.readonly import ReadOnlyTools


class ActiveToolBoundaryTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_gateway(portable=True)
        self.elapsed_ns = 0
        self.timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.elapsed_ns)
        self.timer.configure(self.identity)
        def unexpected(*args):
            raise AssertionError("This tool-only test must not dispatch a graph or model")
        self.coordinator = GraphCoordinator(self.scheduler, unexpected)
        self.models = ModelGateway(self.db, self.scheduler, self.store, unexpected,
            source_check=unexpected, checkpoint_check=unexpected)
        self.activity = RunActivityService(self.scheduler, self.timer, coordinator=self.coordinator,
            models=self.models, tools=self.gateway)

    def test_checkpoint_notification_is_atomic_and_only_emitted_for_changed_time(self):
        def events():
            with self.db.snapshot() as connection:
                return [dict(row) for row in connection.execute(
                    "SELECT * FROM run_events WHERE type='budget.updated' ORDER BY seq")]

        original_events = events()
        idle = self.activity.checkpoint(self.identity)
        self.assertIsNone(idle["interval"])
        self.assertEqual(events(), original_events)
        with self.db.transaction() as tx:
            self.timer.begin(tx, self.identity)
            tx.commit()
        self.elapsed_ns = 2_000_000_000
        with self.db.transaction() as tx:
            rolled_back = self.activity.checkpoint_in(tx, self.identity)
            self.assertEqual(rolled_back["total_ns"], self.elapsed_ns)
        self.assertEqual(events(), original_events)
        with self.db.transaction() as tx:
            self.assertEqual(self.timer.snapshot(tx, self.identity)["total_ns"], 0)
        committed = self.activity.checkpoint(self.identity)
        self.assertEqual(committed, rolled_back)
        changed_events = events()
        self.assertEqual(len(changed_events), len(original_events) + 1)
        self.assertEqual(self.activity.checkpoint(self.identity), committed)
        self.assertEqual(events(), changed_events)
        with self.db.transaction() as tx:
            self.timer.close(tx, self.identity, reason="pause", evidence={"stopped": True})
            tx.commit()
        self.elapsed_ns = 100_000_000_000
        self.assertEqual(self.activity.checkpoint(self.identity)["total_ns"], 2_000_000_000)
        self.assertEqual(events(), changed_events)

    async def test_limit_between_reservation_and_physical_claim_is_not_started(self):
        prepared = self.prepare()
        original = ToolExecutor.execute

        async def delayed(executor, *args):
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
            self.elapsed_ns = 60_000_000_000
            return await original(executor, *args)

        with patch.object(ToolExecutor, "execute", delayed), patch.object(ReadOnlyTools, "read_file",
                side_effect=AssertionError("Expired reservation must not enter the handler")):
            result = await self.gateway.execute(prepared)
            self.assertEqual(await self.gateway.execute(prepared), result)
        self.assertEqual(result.result["kind"], "not_started")
        self.assertEqual(result.result["reason_code"], "RUN_ACTIVE_TIME_EXCEEDED")
        self.assertFalse(result.adopted)
        with self.db.snapshot() as connection:
            call = connection.execute("SELECT * FROM tool_calls").fetchone()
            self.assertIsNotNone(call["reservation_id"])
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_observations").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT active_seconds FROM budget_accounts").fetchone()[0], 60)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    async def test_executed_result_over_limit_is_retained_without_adoption_or_replay(self):
        prepared = self.prepare()
        original = ReadOnlyTools.read_file
        visits = []

        def observed(native, arguments):
            visits.append(arguments)
            result = original(native, arguments)
            self.elapsed_ns = 61_000_000_000
            return result

        with patch.object(ReadOnlyTools, "read_file", observed):
            result = await self.gateway.execute(prepared)
            self.assertEqual(await self.gateway.execute(prepared), result)
        self.assertEqual(len(visits), 1)
        self.assertEqual(result.status, "succeeded")
        self.assertFalse(result.adopted)
        self.assertIsNotNone(result.observation_id)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT adopted FROM tool_observations").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT active_seconds FROM budget_accounts").fetchone()[0], 61)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)


class ActiveTimeBoundaryTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_agent()
        self.elapsed_ns = 0
        self.timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: self.elapsed_ns)
        self.timer.configure(self.identity)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def at(self, seconds):
        self.elapsed_ns = seconds * 1_000_000_000

    async def open_graph(self):
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "agent_checkpoints.sqlite3"))
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory, human=self.human, inputs=self.runtime.inputs)
        self.activity = RunActivityService(self.scheduler, self.timer, coordinator=self.coordinator,
                                          models=self.gateway, tools=self.tool_gateway)
        with self.db.snapshot() as connection:
            trigger = connection.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?", (self.run["id"],)).fetchone()[0]
        self.position = await self.coordinator.start(self.identity, self.segment(), {"identity": asdict(self.identity),
            "trigger_ref": trigger, "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        return trigger

    def facts(self):
        with self.db.transaction() as tx:
            return self.timer.snapshot(tx, self.identity)

    async def test_actual_nested_sdk_and_root_share_one_elapsed_interval(self):
        self.at(100)
        self.assertEqual(self.facts()["total_ns"], 0)
        self.assertIsNone(self.facts()["interval"])
        await self.prepare_first_request()
        self.at(102)
        response = self.response

        def observed(*args):
            self.at(112)
            return response(*args)

        with patch.object(self, "response", side_effect=observed):
            await self.next_segment()
        self.assertEqual(len(self.requests), 1)
        facts = self.facts()
        self.assertEqual(facts["total_ns"], 12_000_000_000)
        self.assertEqual(facts["interval"]["ordinal"], 1)
        self.assertEqual(facts["interval"]["status"], "open")
        with self.db.snapshot() as connection:
            account = connection.execute("SELECT * FROM budget_accounts WHERE run_id=?", (self.run["id"],)).fetchone()
            self.assertEqual((account["active_seconds"], account["reserved_seconds"]), (12.0, 0.0))
            self.assertIsNotNone(connection.execute("SELECT accepted_attempt_id FROM model_steps").fetchone()[0])
        self.at(115)
        self.assertEqual(self.activity.checkpoint(self.identity)["active_seconds"], 15)

    async def test_retry_boundary_charges_elapsed_wait_without_precharging_future_delay(self):
        await self.prepare_first_request()

        def limited(spec, request):
            self.requests.append(("planner", request))
            self.at(10)
            return httpx.Response(429, headers={"Retry-After": "12"}, json={"error": {"message": "limited"}})

        with patch.object(self, "response", side_effect=limited):
            await self.next_segment()
        with self.db.snapshot() as connection:
            attempt = connection.execute("SELECT * FROM model_attempts").fetchone()
            self.assertIsNotNone(attempt["retry_at"])
            self.assertEqual(connection.execute("SELECT status FROM model_steps").fetchone()[0], "retry_wait")
        self.assertEqual(self.facts()["active_seconds"], 10)
        self.at(13)
        self.assertEqual(self.activity.checkpoint(self.identity)["active_seconds"], 13)
        self.assertEqual(self.activity.checkpoint(self.identity)["active_seconds"], 13)
        self.assertEqual(len(self.requests), 1)

    async def test_pause_tail_counts_but_confirmed_idle_and_continue_only_do_not(self):
        await self.open_graph()
        self.at(5)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        self.at(9)
        pause = RunPauseService(self.scheduler, coordinator=self.coordinator, models=self.gateway, tools=self.tool_gateway)
        receipt = await pause.confirm_pause(self.identity, expected_pause_generation=1)
        self.assertEqual((self.facts()["active_seconds"], self.facts()["interval"]["close_reason"]), (9, "pause"))
        self.at(100)
        self.assertEqual(await pause.confirm_pause(self.identity, expected_pause_generation=1), receipt)
        self.assertEqual(self.activity.checkpoint(self.identity)["active_seconds"], 9)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1, "continue", "continue"))
        self.at(120)
        self.assertEqual(self.activity.checkpoint(self.identity)["active_seconds"], 9)
        await self.next_segment()
        self.at(123)
        self.assertEqual(self.activity.checkpoint(self.identity)["active_seconds"], 12)
        self.assertEqual(self.facts()["interval"]["ordinal"], 2)

    async def test_real_question_wait_and_paused_answer_remain_idle_until_resume(self):
        self.question_before_plan = True
        await self.open_graph()
        for index in range(16):
            if self.position.kind == "human_wait":
                break
            self.at(index + 1)
            await self.next_segment()
        self.assertEqual(self.position.kind, "human_wait")
        stopped = self.facts()
        self.assertEqual(stopped["interval"]["close_reason"], "human")
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        await RunPauseService(self.scheduler, coordinator=self.coordinator, models=self.gateway,
                             tools=self.tool_gateway).confirm_pause(self.identity, expected_pause_generation=1)
        self.at(100)
        binding = self.position.waits[0].binding
        question = self.human.get(self.identity, binding)
        self.human.answer(self.identity, binding, {"question_revision": binding.revision,
            "expected_question_version": question["version"], "disposition": "submitted",
            "values": {"target": "confirmed target"}}, idempotency_key="answer")
        intent = self.human.pending_intent(self.identity, binding)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            await self.coordinator.resume(self.position, self.segment(), intent)
        self.assertEqual(self.activity.checkpoint(self.identity), stopped)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1, "continue", "continue"))
        self.position = await self.coordinator.resume(self.position, self.segment(), intent)
        self.at(102)
        self.assertEqual(self.activity.checkpoint(self.identity)["total_ns"], stopped["total_ns"] + 2_000_000_000)

    async def test_formal_cancellation_closes_original_time_once(self):
        await self.open_graph()
        self.at(9)
        cancellation = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("time-cancel-v1", 1))
        command = cancellation.request_cancel(self.identity,
            expected_run_version=self.service.get(self.run["id"])["version"], idempotency_key="cancel")
        result = await cancellation.settle_cancel(self.identity, command_id=command["command_id"])
        before = self.facts()
        self.assertEqual((result["status"], before["active_seconds"], before["interval"]["close_reason"]),
                         ("cancelled", 9, "terminal"))
        self.at(100)
        self.assertEqual(await cancellation.settle_cancel(self.identity, command_id=command["command_id"]), result)
        self.assertEqual(self.facts(), before)

    async def test_configured_mode_requires_owner_and_exact_limit_blocks_new_segment(self):
        with self.assertRaisesRegex(AdmissionDenied, "ACTIVE_TIME_OWNER_REQUIRED"):
            self.scheduler.reserve(self.identity, segment_id="unowned", operation="start", request={})
        await self.open_graph()
        self.elapsed_ns = self.facts()["limit_ns"]
        with self.assertRaisesRegex(AdmissionDenied, "RUN_ACTIVE_TIME_EXCEEDED"):
            await self.next_segment()
        persisted = self.activity.checkpoint(self.identity)
        self.assertEqual(persisted["total_ns"], persisted["limit_ns"])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_segments").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
