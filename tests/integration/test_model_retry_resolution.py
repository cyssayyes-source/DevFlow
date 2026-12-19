"""The original execution owner consumes durable retry decisions, offline."""

import asyncio
from datetime import datetime
import os
from unittest.mock import patch
import unittest

import httpx

from contracts.validation import loads
from tests.support.conversations import conversation_service
from devflow.runtime.model_retry import ModelRetryService
from devflow.application.runs.control import PauseCommand
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.profiles import FrozenRunProfile
from devflow.tools.validation import canonical_bytes
from tests.integration import test_execution_owner as fixture


@unittest.skipUnless(os.name == "nt", "Uses ExecutionOwnerTests' real Windows process and workspace")
class ModelRetryResolutionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = fixture.ExecutionOwnerTests("test_construction_never_starts_queued_work_and_empty_cleanup_changes_no_facts")
        self.f._asyncioTestContext = self._asyncioTestContext
        self.f.addCleanup = self.addCleanup
        self.f.addAsyncCleanup = self.addAsyncCleanup
        self.f.enterAsyncContext = self.enterAsyncContext
        await self.f.asyncSetUp()
        f = self.f
        profile = f.profiled.document()
        profile.update(graph_version=CONTROLLED_RUN_GRAPH_VERSION, state_schema_version=CONTROLLED_RUN_STATE_VERSION)
        retry_session = conversation_service(f.db).create_session(
            workspace_id=f.run["workspace_id"], title="Model retry resolution")['id']
        self.run = f.create_run(FrozenRunProfile(canonical_bytes(profile)), "controlled-retry", session=retry_session)
        f.scheduler.clock = lambda: f.now
        self.calls = []
        self.second = asyncio.Event()
        self.release = asyncio.Event()

        async def response(request):
            self.calls.append(request)
            if len(self.calls) == 1:
                return httpx.Response(429, headers={"Retry-After": "12"}, json={"error": {
                    "message": "offline limit", "type": "rate_limit_error", "code": "rate_limit"}})
            self.second.set()
            await self.release.wait()
            return httpx.Response(503, json={"error": {"message": "offline stop"}})

        self.owner = f.build(http_transport_factory=lambda spec: httpx.MockTransport(response))
        self.retry_facts = None
        inspect = self.owner.coordinator.inspect_stopped_boundary

        async def observe_boundary(position):
            facts = await inspect(position)
            if facts.model_retry is not None:
                self.retry_facts = facts
            return facts

        self.owner.coordinator.inspect_stopped_boundary = observe_boundary
        self.owner.activity.ledger._clock = lambda: 0
        self.owner.models._jitter = lambda: 0
        self.addAsyncCleanup(self.cleanup_original)
        self.driver = self.owner.start(self.run["id"])

    async def cleanup_original(self):
        self.release.set()
        if self.driver._task is not None:
            await self.driver.stop_and_drain(timeout=10)

    async def until(self, predicate, timeout=90):
        async with asyncio.timeout(timeout):
            while not predicate():
                if self.driver._task.done():
                    self.fail(str(await self.driver.wait()))
                await asyncio.sleep(0.02)

    def receipts(self):
        with self.f.db.snapshot() as db:
            return [dict(row) for row in db.execute("SELECT * FROM command_receipts WHERE scope LIKE 'model_retry:%' ORDER BY rowid")]

    async def parked(self):
        await self.until(lambda: self.driver.phase == "retry_wait" and len(self.receipts()) == 1)
        facts = self.retry_facts
        self.assertIsNotNone(facts)
        self.assertEqual(facts.position, self.driver.position)
        self.assertIsNotNone(facts.model_retry)
        self.assertEqual((len(self.calls), len(self.f.credential_reads)), (1, 1))
        receipt = self.receipts()[0]
        self.assertEqual(loads(receipt["response_body"])["resolution"]["disposition"], "wait")
        with self.f.db.snapshot() as db:
            attempt = dict(db.execute("SELECT * FROM model_attempts WHERE run_id=?", (self.run["id"],)).fetchone())
        self.assertIsNotNone(attempt["local_retirement_ref"])
        return facts, attempt, receipt

    async def cancel_original(self):
        run = self.f.runs.get(self.run["id"])
        self.driver.cancellation.request_cancel(self.driver.identity, expected_run_version=run["version"],
                                               idempotency_key="retry-final-cancel")
        self.driver.notify()
        result = await asyncio.wait_for(self.driver.wait(), 30)
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(self.f.rows("workspace_claims", self.run["id"]), [])
        self.assertEqual(len([row for row in self.f.rows("run_events", self.run["id"])
                              if row["type"] == "run.finished"]), 1)

    async def test_wait_is_bounded_then_ready_reuses_original_step_and_final_send(self):
        facts, first, receipt = await self.parked()
        rows = self.receipts()
        checkpoint = self.driver.position
        rebuilt = ModelRetryService(self.owner.models, self.owner.sources)
        for _ in range(3):
            self.assertFalse(rebuilt.should_advance(checkpoint, facts.model_retry.step, facts.model_retry.outcome))
            self.driver.notify()
            await asyncio.sleep(0.02)
        self.assertEqual(self.receipts(), rows)
        self.assertEqual(self.driver.position, checkpoint)
        original_check = self.owner.runtime.model_retries._checkpoint
        checked_owner_changes = []

        async def verify_retry(identity, step, outcome):
            coordinator = self.owner.coordinator
            owned = coordinator._active_reader(identity)
            with patch.object(coordinator, "_active_reader", side_effect=[owned, object()]):
                with self.assertRaisesRegex(AdmissionDenied, "GRAPH_ACTIVE_DRIVER_CHANGED"):
                    await original_check(identity, step, outcome)
            checked_owner_changes.append(step)
            return await original_check(identity, step, outcome)

        self.owner.runtime.model_retries._checkpoint = verify_retry
        self.f.now = datetime.fromisoformat(first["retry_at"].replace("Z", "+00:00"))
        self.driver.notify()
        await self.until(self.second.is_set)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.calls[0].content, self.calls[1].content)
        current = self.f.rows("model_attempts", self.run["id"])
        self.assertEqual(current[0], first)
        self.assertEqual(current[1]["model_step_id"], first["model_step_id"])
        self.assertEqual([loads(row["response_body"])["resolution"]["disposition"] for row in self.receipts()], ["wait", "ready"])
        self.assertEqual(self.receipts()[0], receipt)
        self.assertEqual(checked_owner_changes, [facts.model_retry.step])
        await self.cancel_original()

    async def test_guidance_supersedes_before_due_then_fresh_planner_uses_confirmed_input(self):
        facts, first, receipt = await self.parked()
        original_position = self.driver.position
        pause = self.f.scheduler.set_pause(PauseCommand(self.run["id"], 0, "retry-pause", "pause"))
        await self.until(lambda: self.f.runs.get(self.run["id"])["pause_status"] == "paused")
        self.owner.inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Use the revised requirement"},
                                  idempotency_key="retry-new-input")
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            self.owner.runtime.model_retries.should_advance(original_position, facts.model_retry.step, facts.model_retry.outcome)
        self.assertEqual(self.receipts(), [receipt])
        self.f.scheduler.set_pause(PauseCommand(self.run["id"], pause.pause_generation, "retry-continue", "continue"))
        self.driver.notify()
        await self.until(self.second.is_set)
        self.assertLess(self.f.now, datetime.fromisoformat(first["retry_at"].replace("Z", "+00:00")))
        attempts = self.f.rows("model_attempts", self.run["id"])
        self.assertEqual(attempts[0], first)
        self.assertNotEqual(attempts[1]["model_step_id"], first["model_step_id"])
        self.assertEqual(attempts[1]["attempt_no"], 1)
        self.assertIn(b"revised requirement", self.calls[1].content)
        self.assertEqual([loads(row["response_body"])["resolution"]["disposition"] for row in self.receipts()], ["wait", "superseded"])
        with self.f.db.snapshot() as db:
            self.assertEqual(tuple(db.execute("SELECT received_input_seq,applied_input_seq FROM runs WHERE id=?", (self.run["id"],)).fetchone()), (1, 1))
            self.assertEqual(db.execute("SELECT status FROM model_steps WHERE id=?", (first["model_step_id"],)).fetchone()[0], "superseded")
        await self.cancel_original()
