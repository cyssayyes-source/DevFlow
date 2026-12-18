"""Native-confirmed question control at an actual retained Run wait."""

import asyncio
import os
import unittest

from contracts.validation import ContractError
from devflow.runtime.desktop_controls import DesktopControls
from devflow.application.common.credentials import SecretValue
from tests.integration.test_generation import GenerationFixture


@unittest.skipUnless(os.name == "nt", "Uses actual Windows owner and offline SDK")
class DesktopQuestionControlTests(GenerationFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await self.setup_generation()
        self.controls = DesktopControls(self.owner, self.shutdown)

    async def test_answer_while_paused_records_one_intent_without_resuming_original_graph(self):
        f = self.f
        f.question_before_plan = True
        prepared = await self.prepare()
        reference = prepared["intent"]
        run = self.intents.confirm(reference["intent_id"], digest=reference["sha256"],
            confirmation_scope=reference["confirmation_scope"], confirmation_id="confirmation_original")
        self.credentials.install(reference["intent_id"], digest=reference["sha256"],
            confirmation_scope=reference["confirmation_scope"], confirmation_id="confirmation_original",
            secret=SecretValue("offline-question-control"))
        f.release_request.set()
        driver = self.owner.start_confirmed(run["id"])
        await asyncio.wait_for(f.entered.wait(), 90)
        f.transports[0].release_close.set()
        async with asyncio.timeout(120):
            while driver.phase != "human_wait":
                if driver._task.done():
                    self.fail(str(await driver.wait()))
                await asyncio.sleep(0.02)
        binding = driver.position.waits[0].binding
        question = self.owner.human.get(driver.identity, binding)
        self.assertEqual(question["status"], "pending")
        status, paused = await self.controls.execute("pauseRun", run["id"], {"expected_pause_generation": 0}, idempotency_key="pause-question")
        self.assertIn(status, (200, 202))
        async with asyncio.timeout(20):
            while f.runs.get(run["id"])["pause_status"] != "paused":
                await asyncio.sleep(0.02)
        original = driver.position
        original_loop, original_watch = driver._task, driver.supervisor._task
        invalid = {"question_revision": binding.revision, "expected_question_version": question["version"],
                   "disposition": "submitted", "values": {"target": 7}}
        with self.assertRaises(ContractError):
            await self.controls.execute("answerQuestion", binding.wait_id, invalid,
                                        idempotency_key="answer-invalid")
        self.assertEqual(self.f.health.snapshot().status, "healthy")
        self.assertFalse(self.owner._closed)
        request = {"question_revision": binding.revision, "expected_question_version": question["version"],
                   "disposition": "submitted", "values": {"target": "Original target"}}
        status, answer = await self.controls.execute("answerQuestion", binding.wait_id, request,
                                                    idempotency_key="answer-original")
        self.assertEqual((status, answer["run"]["pause_status"], answer["run"]["status"]), (202, "paused", "running"))
        self.assertEqual(answer["input"]["status"], "received")
        self.assertEqual(answer["input"]["run_id"], run["id"])
        self.assertIs(driver._task, original_loop)
        self.assertIs(driver.supervisor._task, original_watch)
        await asyncio.sleep(0.1)
        self.assertEqual(driver.position, original)
        self.assertEqual(len(f.http_requests), 1)
        with f.db.snapshot() as connection:
            intents = [tuple(row) for row in connection.execute("SELECT i.id,i.status FROM question_resume_intents i "
                "JOIN questions q ON q.id=i.question_id WHERE q.run_id=?", (run["id"],))]
        self.assertEqual(len(intents), 1)
        self.assertEqual(intents[0][0], answer["resume_intent_id"])
        before = f.durable()
        self.assertEqual(await self.controls.execute("answerQuestion", binding.wait_id, request,
            idempotency_key="answer-original"), (status, answer))
        self.assertEqual(f.durable(), before)
        version = f.runs.get(run["id"])["version"]
        cancelled = await self.controls.execute("cancelRun", run["id"], {"expected_run_version": version},
                                                idempotency_key="cancel-question")
        self.assertEqual(cancelled[0], 202)
        await asyncio.wait_for(driver.wait(), 40)
        self.assertEqual(f.runs.get(run["id"])["status"], "cancelled")
        self.assertEqual(len(f.http_requests), 1)
        before = f.durable()
        self.assertEqual(await self.controls.execute("answerQuestion", binding.wait_id, request,
            idempotency_key="answer-original"), (status, answer))
        self.assertEqual(f.durable(), before)
        self.assertEqual(f.rows("workspace_claims", run["id"]), [])


if __name__ == "__main__":
    unittest.main()
