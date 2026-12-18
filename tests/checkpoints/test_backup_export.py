"""Stable exporter consumes actual nested B graphs without granting restoration."""

import asyncio
from contextlib import closing
import hashlib
import os
import sqlite3
import unittest
from unittest.mock import patch

from devflow.infrastructure.backups import verify_backup
from devflow.runtime.backup import BackupExporter
from devflow.runtime.capture import RuntimeCapture
from devflow.runtime.pause import RunPauseService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from tests.integration.test_run_supervision import SupervisorFixture


class NestedWaitExportContract(SupervisorFixture):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.question_before_plan = True
        await self.open_graph()
        await self.watch()
        self.parent = self.root / "backups"
        self.parent.mkdir()
        self.exporter = BackupExporter(RuntimeCapture(self.activity, self.store, self.saver), self.parent)

    def business_rows(self):
        with self.db.snapshot() as connection:
            return tuple(connection.iterdump())

    async def test_export_preserves_answered_paused_nested_wait_and_original_resume(self):
        for index in range(16):
            if self.position.kind == "human_wait":
                break
            self.at(index + 1)
            await self.next_segment()
        else:
            self.fail("The actual registered question did not enter its nested wait")
        position = self.position
        wait = position.waits[0]
        self.assertTrue(wait.checkpoint_namespace)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, idempotency_key="export-pause", action="pause"))
        await RunPauseService(self.scheduler, coordinator=self.coordinator, models=self.gateway,
                             tools=self.tool_gateway).confirm_pause(self.identity, expected_pause_generation=1)
        question = self.human.get(self.identity, wait.binding)
        answer = self.human.answer(self.identity, wait.binding, {
            "question_revision": wait.binding.revision, "expected_question_version": question["version"],
            "disposition": "submitted", "values": {"target": "Original answer retained during export"},
        }, idempotency_key="export-answer")
        self.assertEqual(answer["input"]["status"], "received")
        intent = self.human.pending_intent(self.identity, wait.binding)
        self.assertIsNotNone(intent)
        waiting = await self.driver.inspect_wait(wait.binding)
        self.assertEqual(waiting.status, "entered")
        question = self.human.get(self.identity, wait.binding)
        before = self.business_rows()
        checkpoints = {table: await self.saver.conn.execute_fetchall("SELECT * FROM " + table + " ORDER BY rowid")
                       for table in ("checkpoints", "writes")}
        self.assertGreater(len({row[1] for row in checkpoints["checkpoints"]}), 1)
        self.assertTrue(checkpoints["writes"])
        interval = self.facts()["interval"]
        self.assertEqual(interval["status"], "closed")
        stopped_time = self.facts()["total_ns"]
        self.assertGreater(stopped_time, 0)
        watcher = self.supervisor._task
        requests, credentials = len(self.requests), len(self.credential_reads)
        self.assertEqual(requests, 1)
        self.at(100)

        with patch.object(self.saver.serde, "loads_typed", side_effect=AssertionError("Export cannot decode graph payloads")):
            result = await self.exporter.export()
            verified = verify_backup(result.path)
        self.assertEqual(await self.exporter.wait(), result)
        self.assertEqual(list(self.parent.glob("backup_*")), [result.path])
        self.assertEqual(list(self.parent.glob("pending_*")), [])
        self.assertEqual(verified.manifest_sha256, result.manifest_sha256)
        self.assertEqual((verified.checkpoint_rows, verified.write_rows),
                         (len(checkpoints["checkpoints"]), len(checkpoints["writes"])))
        boundary, = verified.manifest.runs
        self.assertEqual((boundary.run_id, boundary.graph_thread_id),
                         (self.identity.run_id, self.identity.graph_thread_id))
        references = {(reference.checkpoint_namespace, reference.checkpoint_id)
                      for segment in boundary.positions for reference in segment.checkpoints}
        self.assertIn(("", position.checkpoint_id), references)
        self.assertIn((wait.checkpoint_namespace, wait.checkpoint_id), references)
        with closing(sqlite3.connect((result.path / "checkpoints.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True)) as copied:
            for table, rows in checkpoints.items():
                self.assertEqual(copied.execute("SELECT * FROM " + table + " ORDER BY rowid").fetchall(), rows)
        with closing(sqlite3.connect((result.path / "business.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True)) as copied:
            self.assertEqual(tuple(copied.iterdump()), before)
            self.assertEqual(copied.execute("SELECT status FROM question_resume_intents").fetchall(), [("pending",)])
            self.assertEqual(copied.execute("SELECT status FROM run_input_entries WHERE kind='answer'").fetchall(), [("received",)])
            registered = {row[0] for row in copied.execute("SELECT id FROM artifacts UNION ALL SELECT id FROM catalog_artifacts")}
        self.assertEqual({entry.artifact_id for entry in verified.manifest.artifacts}, registered)
        for entry in verified.manifest.artifacts:
            content = (result.path / entry.path).read_bytes()
            self.assertEqual(content, (self.root / entry.path).read_bytes())
            self.assertEqual((len(content), hashlib.sha256(content).hexdigest()), (entry.size_bytes, entry.sha256))
        self.assertEqual(self.business_rows(), before)
        self.assertEqual(await self.driver.inspect(), position)
        self.assertEqual(await self.driver.inspect_wait(wait.binding), waiting)
        self.assertEqual(self.human.get(self.identity, wait.binding), question)
        self.assertEqual(self.human.pending_intent(self.identity, wait.binding), intent)
        self.assertEqual(self.facts()["interval"], interval)
        self.assertEqual(self.facts()["total_ns"], stopped_time)
        self.assertIs(self.supervisor._task, watcher)
        self.assertFalse(watcher.done())
        self.assertEqual((len(self.requests), len(self.credential_reads)), (requests, credentials))
        self.assertEqual(self.health.snapshot().status, "healthy")
        self.assertFalse(self.health.snapshot().maintenance_reasons)
        self.retained()

        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            await self.coordinator.resume(position, self.segment(), intent)
        self.scheduler.set_pause(PauseCommand(self.run["id"], 1, idempotency_key="export-continue", action="continue"))
        segment = self.segment()
        self.position = await self.coordinator.resume(position, segment, intent)
        self.assertEqual(await self.coordinator.resume(position, segment, intent), self.position)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM question_resume_intents").fetchall()[0][0], "settled")
        self.assertIsNone(self.service.get(self.run["id"])["blocking_question_id"])
        self.assertEqual((len(self.requests), len(self.credential_reads)), (requests, credentials))
        self.assertEqual(verify_backup(result.path), verified)
        with closing(sqlite3.connect((result.path / "business.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True)) as copied:
            self.assertEqual(tuple(copied.iterdump()), before)
        self.retained()


@unittest.skipUnless(os.name == "nt", "Native Windows backup publication")
class OpenAINestedWaitExportTests(NestedWaitExportContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


@unittest.skipUnless(os.name == "nt", "Native Windows backup publication")
class DeepSeekNestedWaitExportTests(NestedWaitExportContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"
    streaming = True
    thinking = True


if __name__ == "__main__":
    unittest.main()
