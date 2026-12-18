"""Explicit candidate profile over the original retained RunDriver.

Offline ChatDeepSeek, real SQLite stores and a Windows patch; this does not
select the candidate in the production execution owner or desktop preset.
"""

import asyncio
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.run_graph import compile_tool_control_run_graph
from tests.support.conversations import conversation_service
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.dispatch import GraphCoordinator
from devflow.application.runs.control import PauseCommand
from devflow.agent.state.tool_control import TOOL_CONTROL_GRAPH_VERSION, TOOL_CONTROL_STATE_VERSION
from devflow.runtime.run_driver import RunDriver
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunService
from devflow.workspaces.models import WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.agent import test_tool_control_runtime as actual
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


@unittest.skipUnless(os.name == "nt", "Uses the actual Windows workspace and patch journal")
class ToolControlDriverTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    native_read = True
    provider_id = "deepseek"
    setup_native_read = actual.ToolControlRuntimeTests.setup_native_read
    rebuild_runtime = actual.ToolControlRuntimeTests.rebuild_runtime
    checkpoint_rows = actual.ToolControlRuntimeTests.checkpoint_rows
    drain_runtime = actual.ToolControlRuntimeTests.drain_runtime

    def rows(self, table):
        with self.db.snapshot() as db:
            if table == "human_resume_intents":
                return [dict(row) for row in db.execute(
                    "SELECT i.* FROM human_resume_intents i JOIN approvals a ON a.id=i.approval_id "
                    "WHERE a.run_id=? ORDER BY i.rowid", (self.run["id"],))]
            if table == "patch_authorizations":
                return [dict(row) for row in db.execute(
                    "SELECT p.* FROM patch_authorizations p JOIN tool_calls c ON c.id=p.call_id "
                    "WHERE c.run_id=? ORDER BY p.rowid", (self.run["id"],))]
            return [dict(row) for row in db.execute(
                f"SELECT * FROM {table} WHERE run_id=? ORDER BY rowid", (self.run["id"],))]

    def response(self, spec, request):
        if spec.document()["role"] == "actor":
            return actual.ToolControlRuntimeTests.response(self, spec, request)
        return AgentRuntimeFixture.response(self, spec, request)

    def setUp(self):
        self.setup_agent()
        self.legacy_run = self.run
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name)
        (self.repo / "note.txt").write_bytes(b"original\n")
        observe = lambda value: WorkspaceRoot(str(Path(value).absolute()), WindowsWorkspace(value).root_identity)
        workspace = workspace_registration_service(self.db, observe_root=observe).create(name="Profiled patch", root=str(self.repo))
        self.session_id = conversation_service(self.db).create_session(
            workspace_id=workspace["id"], title="Retained original approval")["id"]
        self.service = RunService(self.db, self.catalog_manager.metadata,
            observe_root=observe, health=self.health,
            patch_tools=(self.actor_tools[0][1],))
        self.frozen_profile = FrozenRunProfile.create(
            profile_id="tool_control_driver", profile_version=1,
            provider_binding=self.binding, model_binding=self.model, catalog=self.catalog,
            actor_tools=self.actor_tools, capabilities=self.capabilities,
            graph_version=TOOL_CONTROL_GRAPH_VERSION, state_schema_version=TOOL_CONTROL_STATE_VERSION,
            max_tool_calls=1, max_output_tokens=1000, timeout_seconds=10, streaming=False,
            capacity=self.capacity, estimate_policy=self.policy,
            requirements=self.requirements, loop_policy=self.loop_policy)
        self.run = self.service.create_profiled(self.session_id, {
            "text": "Update the reviewed note", "execution_mode": "controlled_local",
            "model": {key: self.profile[key] for key in ("provider_id", "model_id", "api_profile")}
                | {"configuration_ref": self.binding.config_id},
            "budget": {"max_model_attempts": 20, "max_attempts_per_step": 2,
                "max_total_tokens": 1000000, "max_output_tokens_per_attempt": 1000,
                "max_active_seconds": 600, "deadline_seconds": 3600, "max_graph_steps": 100},
        }, idempotency_key="tool-control-driver", profiles=TrustedRunProfiles((self.frozen_profile,)))
        self.identity = self.scheduler.schedule(self.run["id"])
        self.rebuild_runtime()
        self.pause_after_approval = False
        self.pause_before_observation = False
        self.after_calls = []
        original_after = self.runtime.after_wait

        async def after_wait(*args):
            if self.pause_after_approval:
                self.pause_after_approval = False
                self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
                    idempotency_key="driver-approval-pause", action="pause"))
            route = await original_after(*args)
            self.after_calls.append((args, route))
            return route

        self.runtime.after_wait = after_wait
        original_persist = self.runtime.persist_loop_update
        original_verify = self.runtime.verify_tool_group

        async def verify_group(*args):
            result = await original_verify(*args)
            if self.pause_before_observation:
                self.scheduler.set_pause(PauseCommand(self.run["id"], 2,
                    idempotency_key="driver-complete-group-pause", action="pause"))
            return result

        async def persist(identity, previous, update):
            await original_persist(identity, previous, update)
            if not self.pause_before_observation and update.state.events[-1].kind == "observation":
                self.scheduler.set_pause(PauseCommand(self.run["id"], 2,
                    idempotency_key="driver-complete-group-pause", action="pause"))

        self.runtime.verify_tool_group = verify_group
        self.runtime.persist_loop_update = persist

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.scheduler.clock = self.gateway.clock = lambda: self.now
        self.saver = await self.enterAsyncContext(open_checkpoint_store(self.root / "candidate_driver.sqlite3"))
        self.coordinator = GraphCoordinator(self.scheduler, self.driver_factory,
            human=self.human, inputs=self.runtime.inputs)
        self.gateway._checkpoint = self.coordinator.verify_prepared_step
        # Real-time exhaustion has separate consumers; only scheduling is under test.
        timer = RunActiveTime(self.scheduler, monotonic_ns=lambda: 0)
        activity = RunActivityService(self.scheduler, timer, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway)
        self.pump = RunDriver(self.runtime, self.service, activity, self.identity,
            projection_policy=ApprovalRedactionPolicy("tool_control_driver_v1", 1),
            poll_interval=0.05, drain_timeout=10)
        self.addAsyncCleanup(self.drain_pump)

    def driver_factory(self, identity):
        self.driver = DurableGraphAdapter(compile_tool_control_run_graph(self.runtime, self.saver,
            max_tool_calls=1), self.saver, identity)
        self.owned_drivers.append(self.driver)
        return self.driver

    async def drain_pump(self):
        try:
            if self.pump._task is not None:
                self.assertTrue(await self.pump.stop_and_drain(timeout=60))
        finally:
            await self.drain_runtime()

    async def until(self, predicate):
        async with asyncio.timeout(180):
            while not predicate():
                if self.pump._task.done():
                    segments = [(row["operation"], row["status"], row["error_code"])
                                for row in self.rows("graph_segments")]
                    self.fail(f"Original pump ended before boundary: {self.pump._task.result()}; "
                              f"segments={segments}; after_wait={self.after_calls!r}")
                await asyncio.sleep(0.01)

    async def test_frozen_candidate_pump_continues_original_patch_then_cancels_without_replanning(self):
        await self.exercise_original_patch()

    async def test_pause_after_group_verification_settles_original_observation_without_replanning(self):
        self.pause_before_observation = True
        await self.exercise_original_patch()

    async def exercise_original_patch(self):
        self.assertEqual(self.service.runtime_profile(self.run["id"]), self.frozen_profile)
        self.pump.start()
        await self.until(lambda: self.pump.phase == "human_wait")
        original_loop, original_watch = self.pump._task, self.pump.supervisor._task
        wait = self.pump.position.waits[0]
        approval = self.human.get(self.identity, wait.binding)
        decision = {"decision": "approve", "approval_revision": wait.binding.revision,
            "expected_approval_version": approval["version"],
            "expected_run_version": self.service.get(self.run["id"])["version"]}
        receipt = self.human.decide(self.identity, wait.binding, decision,
                                    idempotency_key="driver-original-approval")
        intent = self.human.pending_intent(self.identity, wait.binding)
        self.pause_after_approval = True
        self.pump.notify()
        await self.until(lambda: self.service.get(self.run["id"])["pause_status"] == "paused"
                         and self.pump._turn_task is None)
        self.assertEqual(self.pump.position.tasks[-1].node, "recheck_after_wait")
        self.assertEqual([route for _, route in self.after_calls], ["paused"])
        self.assertEqual(self.after_calls[0][0][2].intent_id, intent.intent_id)
        self.assertEqual(self.rows("approvals")[0]["settled"], 1)
        self.assertEqual(self.rows("human_resume_intents")[0]["status"], "settled")
        original = {name: self.rows(name) for name in
                    ("approvals", "human_resume_intents", "role_tool_mappings", "model_attempts", "model_steps")}
        saved, segments = await self.checkpoint_rows(), self.rows("graph_segments")
        self.pump.notify()
        await asyncio.sleep(0.15)
        self.assertEqual(await self.checkpoint_rows(), saved)
        self.assertEqual(self.rows("graph_segments"), segments)
        self.assertEqual((self.repo / "note.txt").read_bytes(), b"original\n")
        self.assertIsNone(self.rows("tool_calls")[0]["reservation_id"])
        self.assertEqual(self.rows("patch_authorizations"), [])
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
        writes = []
        write_file = WindowsWorkspace.write_file

        def write(workspace, expected, content):
            writes.append(expected.path)
            return write_file(workspace, expected, content)

        with patch.object(WindowsWorkspace, "write_file", write):
            self.scheduler.set_pause(PauseCommand(self.run["id"], 1,
                idempotency_key="driver-original-continue", action="continue"))
            self.pump.notify()
            await self.until(lambda: self.service.get(self.run["id"])["pause_generation"] == 3
                             and self.service.get(self.run["id"])["pause_status"] == "paused"
                             and self.pump._turn_task is None)
        self.assertEqual(writes, ["note.txt"])
        self.assertEqual((self.repo / "note.txt").read_bytes(), b"updated\n")
        self.assertEqual(self.pump.position.next_nodes, ("input_sync",))
        self.assertEqual([route for _, route in self.after_calls], ["paused", "proceed"])
        self.assertEqual(self.after_calls[0][0], self.after_calls[1][0])
        self.assertEqual({name: self.rows(name) for name in original}, original)
        self.assertEqual(len(self.rows("tool_group_results")), 1)
        loop, _ = await self.runtime.loop_snapshot(self.identity)
        self.assertEqual(sum(event.kind == "observation" for event in loop.events), 1)
        self.assertTrue(all(row["status"] == "settled" for row in self.rows("graph_segments")))
        self.assertEqual(len(self.rows("patch_authorizations")), 1)
        call = self.rows("tool_calls")[0]
        self.assertEqual((call["status"], call["adopted"]), ("succeeded", 1))
        self.assertIsNotNone(call["reservation_id"])
        self.assertIs(self.pump._task, original_loop)
        self.assertIs(self.pump.supervisor._task, original_watch)
        self.assertEqual(self.human.decide(self.identity, wait.binding, decision,
            idempotency_key="driver-original-approval"), receipt)
        final_checkpoint = await self.checkpoint_rows()
        accepted = self.pump.cancellation.request_cancel(self.identity,
            expected_run_version=self.service.get(self.run["id"])["version"], idempotency_key="driver-final-cancel")
        self.pump.notify()
        outcome = await asyncio.wait_for(self.pump.wait(), 60)
        self.assertEqual(outcome.status, "cancelled", repr(outcome))
        await asyncio.wait_for(self.pump.supervisor.wait(), 10)
        self.assertEqual(accepted["status"], "cancelling")
        self.assertEqual(self.rows("tool_calls"), [call])
        self.assertEqual({name: self.rows(name) for name in original}, original)
        self.assertEqual(await self.checkpoint_rows(), final_checkpoint)
        self.assertEqual(self.rows("workspace_claims"), [])
        finished = [row for row in self.rows("run_events") if row["type"] == "run.finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual(loads(finished[0]["payload"])["validation_status"], "not_run")
        self.assertEqual([role for role, _ in self.requests], ["planner", "actor"])
        self.assertEqual(self.service.get(self.legacy_run["id"])["status"], "running")


if __name__ == "__main__":
    unittest.main()
