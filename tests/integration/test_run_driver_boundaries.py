"""Run-loop admission, idle lifecycle and candidate/input race boundaries."""

import asyncio
import os
import unittest
from unittest.mock import patch

import httpx

from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.runtime.run_driver import RunDriver
from devflow.runtime.runs import RunCreationError
from tests.integration import test_run_driver as driver_tests
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


@unittest.skipUnless(os.name == "nt", "Uses the real Windows workspace identity")
class RunDriverBoundaryTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    setUp = driver_tests.RunDriverTests.setUp
    asyncSetUp = driver_tests.RunDriverTests.asyncSetUp
    run_service = driver_tests.RunDriverTests.run_service
    rows = driver_tests.RunDriverTests.rows
    facts = driver_tests.RunDriverTests.facts
    driver_factory = driver_tests.RunDriverTests.driver_factory
    drain_pump = driver_tests.RunDriverTests.drain_pump
    http_transport = driver_tests.RunDriverTests.http_transport
    checkpoints = driver_tests.RunDriverTests.checkpoints

    def response(self, spec, request):
        if self.limit_first and not self.requests:
            self.requests.append((spec.document()["role"], request))
            return httpx.Response(429, json={"error": {"message": "Offline boundary rate limit"}})
        return AgentRuntimeFixture.response(self, spec, request)

    async def until(self, check):
        async with asyncio.timeout(90):
            while not check():
                if self.pump._task is not None and self.pump._task.done():
                    self.fail(f"Driver ended before the expected boundary: {self.pump._task.result()}")
                await asyncio.sleep(0.01)

    async def test_legacy_profile_and_foreign_verifier_refuse_before_creating_tasks(self):
        legacy = RunDriver(self.runtime, self.service, self.activity, self.legacy_identity,
            projection_policy=ApprovalRedactionPolicy("driver_boundary", 1))
        before = self.facts()
        with self.assertRaisesRegex(RunCreationError, "RUN_PROFILE_REQUIRED"):
            legacy.start()
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.scheduler.health.snapshot().status, "healthy")
        self.assertIsNone(legacy._task)
        self.assertIsNone(legacy.supervisor._task)
        with patch.object(self.gateway, "_checkpoint", self.checkpoint_check):
            with self.assertRaisesRegex(ValueError, "exact original"):
                RunDriver(self.runtime, self.service, self.activity, self.identity,
                    projection_policy=ApprovalRedactionPolicy("driver_boundary", 1))
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.requests, [])

    async def test_paused_idle_holds_ingress_without_giving_loop_maintenance_access(self):
        self.pump.start()
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0,
            idempotency_key="driver-pause", action="pause"))
        await self.until(lambda: self.service.get(self.run["id"])["pause_status"] == "paused"
                         and self.pump._turn_task is None)
        self.assertEqual(self.rows("graph_segments"), [])
        with self.assertRaisesRegex(AdmissionDenied, "RUN_DRIVER_ALREADY_STARTED"):
            self.pump.start()
        original_loop, original_watch = self.pump._task, self.pump.supervisor._task
        with self.scheduler.health.lifecycle.hold_ingress() as held:
            self.scheduler.health.hold("driver-capture-test")
            try:
                async with self.pump.supervisor.hold_updates("driver-capture-test", timeout=2):
                    before = self.facts()
                    self.pump.notify()
                    await asyncio.sleep(0.2)
                    held.require_held()
                    self.pump.capture_idle()
                    self.assertEqual(self.facts(), before)
                    self.assertEqual(self.pump.phase, "maintenance")
            finally:
                self.scheduler.health.release("driver-capture-test")
        self.assertIs(self.pump._task, original_loop)
        self.assertIs(self.pump.supervisor._task, original_watch)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.rows("graph_segments"), [])
        self.assertTrue(await self.pump.stop_and_drain(timeout=5))
        self.assertEqual((await self.pump.wait()).status, "stopped")
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        self.assertIsNone(self.service.get(self.run["id"]).get("result_message_id"))

    async def test_new_input_at_completion_refuses_without_rewriting_saved_candidate(self):
        original = self.pump.finalizer.complete
        saved = []

        async def compete(identity, *, segment_id, candidate_id):
            saved.append((segment_id, candidate_id, self.pump.position))
            self.runtime.inputs.guidance(identity.run_id,
                {"kind": "guidance", "text": "Clarify the final requirement"}, idempotency_key="completion-race")
            return await original(identity, segment_id=segment_id, candidate_id=candidate_id)

        with patch.object(self.pump.finalizer, "complete", compete):
            self.pump.start()
            result = await asyncio.wait_for(self.pump.wait(), 300)
        self.assertEqual((result.status, result.reason), ("refused", "COMPLETION_INPUT_PENDING"))
        self.assertEqual(result.position, saved[0][2])
        self.assertEqual(len(saved), 1)
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(len(self.rows("agent_completion_candidates")), 1)
        self.assertEqual(self.rows("graph_segments")[-1]["id"], saved[0][0])
        self.assertTrue(all(row["status"] == "settled" for row in self.rows("graph_segments")))
        self.assertEqual(self.service.get(self.run["id"])["status"], "running")
        self.assertEqual(len(self.rows("workspace_claims")), 1)
        self.assertFalse(any(row["type"] == "run.finished" for row in self.rows("run_events")))
        self.assertEqual(len(self.rows("run_input_entries")), 1)
        self.assertEqual(self.rows("run_input_entries")[0]["status"], "received")

    async def test_retry_input_change_refuses_without_advancing_original_nested_checkpoint(self):
        self.limit_first = True
        self.pump.start()
        await self.until(lambda: self.pump.phase == "retry_wait")
        position = self.pump.position
        checkpoints, attempts, segments = await self.checkpoints(), self.rows("model_attempts"), self.rows("graph_segments")
        self.runtime.inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Updated before retry"},
            idempotency_key="retry-input")
        self.pump.notify()
        result = await asyncio.wait_for(self.pump.wait(), 20)
        self.assertEqual((result.status, result.reason), ("refused", "MODEL_CONTEXT_SUPERSEDED"))
        self.assertEqual(result.position, position)
        self.assertEqual(await self.checkpoints(), checkpoints)
        self.assertEqual(self.rows("model_attempts"), attempts)
        self.assertEqual(self.rows("graph_segments"), segments)
        self.assertEqual((len(self.requests), len(self.credential_reads)), (1, 1))
        self.assertEqual(self.service.get(self.run["id"])["status"], "running")
        self.assertEqual(len(self.rows("workspace_claims")), 1)

    async def test_original_cancel_command_settles_inflight_request_once(self):
        self.block_first = True
        self.pump.start()
        await asyncio.wait_for(self.http_entered.wait(), 90)
        attempt = self.rows("model_attempts")[0]
        version = self.service.get(self.run["id"])["version"]
        accepted = self.pump.cancellation.request_cancel(self.identity,
            expected_run_version=version, idempotency_key="driver-cancel")
        self.assertEqual(accepted["status"], "cancelling")
        self.pump.notify()
        result = await asyncio.wait_for(self.pump.wait(), 30)
        self.assertEqual(result.status, "cancelled")
        current = self.rows("model_attempts")
        self.assertEqual(len(current), 1)
        self.assertEqual(current[0]["id"], attempt["id"])
        self.assertIsNotNone(current[0]["local_retirement_ref"])
        self.assertIsNone(self.rows("model_steps")[0]["accepted_attempt_id"])
        self.assertEqual(self.rows("workspace_claims"), [])
        self.assertEqual(len([row for row in self.rows("run_events") if row["type"] == "run.finished"]), 1)
        self.assertTrue(self.http_cancelled)
        self.assertEqual(self.transports[0].close_count, 1)
        self.assertEqual(self.pump.cancellation.request_cancel(self.identity,
            expected_run_version=version, idempotency_key="driver-cancel"), accepted)
