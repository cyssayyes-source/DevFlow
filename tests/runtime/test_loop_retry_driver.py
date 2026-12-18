"""Actual logical graph and retained driver retry; initial Run is a SQL fixture."""

import asyncio
from datetime import datetime
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.runtime.model_retry import ModelRetryService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from tests.runtime import test_loop_run_driver as support


setUpModule = support.setUpModule


class LoopRetryDriverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.h = support.LoopRunDriverTests()
        self.h.addCleanup, self.h.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        self.h.setUp()
        self.f = self.h.f
        self.calls = []

    async def asyncSetUp(self):
        await self.h.asyncSetUp()
        f = self.f
        f.scheduler.clock = lambda: f.now
        f.gateway.clock = lambda: f.now
        f.gateway._jitter = lambda: 0
        f.runtime.model_retries._checkpoint = f.coordinator.verify_model_retry
        self.retry_facts = None
        inspect = f.coordinator.inspect_stopped_boundary

        async def observe_boundary(position):
            facts = await inspect(position)
            if facts.model_retry is not None:
                self.retry_facts = facts
            return facts

        f.coordinator.inspect_stopped_boundary = observe_boundary
        original = f.response

        def response(spec, request):
            self.calls.append(request)
            if len(self.calls) == 1:
                return httpx.Response(429, headers={"Retry-After": "12"},
                    json={"error": {"message": "offline rate limit", "type": "rate_limit_error"}})
            return original(spec, request)

        f.response = response

    def receipts(self):
        return [row for row in self.f.rows("command_receipts") if row["scope"].startswith("model_retry:")]

    async def parked(self):
        self.h.start()
        await self.h.until(lambda: self.h.pump.phase == "retry_wait" and len(self.receipts()) == 1)
        facts = self.retry_facts
        self.assertIsNotNone(facts)
        self.assertEqual(facts.position, self.h.pump.position)
        self.assertIsNotNone(facts.model_retry)
        self.assertEqual((len(self.calls), len(self.f.credential_reads)), (1, 1))
        original = self.f.rows("model_attempts")[0]
        self.assertTrue(original["local_retirement_ref"])
        self.assertEqual(loads(self.receipts()[0]["response_body"])["resolution"]["disposition"], "wait")
        return facts, original

    async def test_original_wait_ready_retries_same_loop_then_reaches_limit(self):
        f = self.f
        facts, original = await self.parked()
        task, watcher = self.h.pump._task, self.h.pump.supervisor._task
        before = self.receipts(), await f.checkpoint_rows(), f.accounting()
        rebuilt = ModelRetryService(f.gateway, f.sources)
        for _ in range(3):
            self.assertFalse(rebuilt.should_advance(facts.position, facts.model_retry.step, facts.model_retry.outcome))
            self.h.pump.notify()
            await asyncio.sleep(0.02)
        self.assertEqual((self.receipts(), await f.checkpoint_rows(), f.accounting()), before)
        f.now = datetime.fromisoformat(original["retry_at"].replace("Z", "+00:00"))
        with patch.object(f.gateway, "retry_ready", side_effect=AssertionError("Legacy retry polling")):
            self.h.pump.notify()
            result = await asyncio.wait_for(self.h.pump.wait(), 180)
        self.assertEqual((result.status, result.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        self.assertIs(self.h.pump._task, task)
        self.assertIs(self.h.pump.supervisor._task, watcher)
        attempts = f.rows("model_attempts")
        self.assertEqual(attempts[0], original)
        self.assertEqual(attempts[0]["model_step_id"], attempts[1]["model_step_id"])
        self.assertEqual([row["attempt_no"] for row in attempts], [1, 2, 1])
        self.assertEqual(self.calls[0].content, self.calls[1].content)
        self.assertEqual([loads(row["response_body"])["resolution"]["disposition"] for row in self.receipts()], ["wait", "ready"])
        self.assertEqual(f.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual(f.accounting()["consumed"]["model_attempts"], 3)
        self.assertEqual((len(self.calls), len(f.credential_reads)), (3, 3))
        self.assertTrue(all(row["local_retirement_ref"] for row in attempts))
        self.assertEqual(f.rows("workspace_claims"), [])
        self.assertEqual(len([row for row in f.rows("run_events") if row["type"] == "run.finished"]), 1)

    async def test_guidance_before_due_supersedes_without_refunding_logical_step(self):
        f = self.f
        facts, original = await self.parked()
        f.scheduler.set_pause(PauseCommand(f.identity.run_id, 0, "retry_pause", "pause"))
        await self.h.until(lambda: f.rows("runs")[-1]["pause_status"] == "paused")
        f.runtime.inputs.guidance(f.identity.run_id, {"kind": "guidance", "text": "Use the revised requirement"},
            idempotency_key="logical_retry_guidance")
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            f.runtime.model_retries.should_advance(facts.position, facts.model_retry.step, facts.model_retry.outcome)
        f.scheduler.set_pause(PauseCommand(f.identity.run_id, 1, "retry_continue", "continue"))
        self.h.pump.notify()
        result = await asyncio.wait_for(self.h.pump.wait(), 180)
        self.assertEqual((result.status, result.reason), ("failed", "MODEL_LOOP_LIMIT_REACHED"))
        attempts = f.rows("model_attempts")
        self.assertEqual(attempts[0], original)
        self.assertNotEqual(attempts[1]["model_step_id"], original["model_step_id"])
        self.assertEqual([row["attempt_no"] for row in attempts], [1, 1])
        self.assertLess(f.now, datetime.fromisoformat(original["retry_at"].replace("Z", "+00:00")))
        self.assertIn(b"revised requirement", self.calls[1].content)
        self.assertEqual([loads(row["response_body"])["resolution"]["disposition"] for row in self.receipts()], ["wait", "superseded"])
        self.assertEqual([row["status"] for row in f.rows("model_steps")], ["superseded", "completed"])
        self.assertEqual(f.accounting()["consumed"]["logical_steps"], 2)
        self.assertEqual((len(self.calls), len(f.credential_reads)), (2, 2))
        self.assertEqual(f.rows("workspace_claims"), [])
        self.assertTrue(all(row["status"] == "settled" for row in f.rows("graph_segments")))
