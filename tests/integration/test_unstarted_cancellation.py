"""Cross-process cancellation requires death and actual dual-store absence."""

from datetime import datetime, timezone
import json
import os
import unittest
from unittest.mock import patch

from devflow.conversations.messages import MessageRepository
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.inputs import InputService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from devflow.runtime.unstarted_cancellation import UnstartedRunCancellation
from tests.integration import test_unstarted_recovery as recovery_fixtures
from tests.runtime.support import RuntimeFixture


@unittest.skipUnless(os.name == "nt", "Actual original Windows backend process")
class UnstartedCancellationTests(RuntimeFixture, unittest.IsolatedAsyncioTestCase):
    asyncSetUp = recovery_fixtures.UnstartedRecoveryTests.asyncSetUp
    launch_original = recovery_fixtures.UnstartedRecoveryTests.launch_original
    stop_child = staticmethod(recovery_fixtures.UnstartedRecoveryTests.stop_child)
    open_current = recovery_fixtures.UnstartedRecoveryTests.open_current
    dead_original = recovery_fixtures.UnstartedRecoveryTests.dead_original
    facts = recovery_fixtures.UnstartedRecoveryTests.facts

    def make_cancellation(self):
        return UnstartedRunCancellation(self.scheduler, self.store,
            projection_policy=ApprovalRedactionPolicy("unstarted-cancel-v1", 1))

    def cancel_intent(self):
        async def unused_stop():
            raise AssertionError("Intent acceptance is not execution retirement")

        DesktopLifecycle(self.db, self.health, self.lease, unused_stop,
                         instance_id="cancel_fixture")._cancel_intents()

    def rows(self, table):
        with self.db.snapshot() as connection:
            return [dict(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]

    async def test_dead_original_cancels_with_original_epoch_and_full_input_disposition(self):
        await self.dead_original()
        self.scheduler.set_pause(PauseCommand(self.run_id, 0, "pause_before_cancel", "pause"))
        InputService(self.scheduler, self.store).guidance(self.run_id,
            {"kind": "guidance", "text": "Keep the original content"}, idempotency_key="guidance")
        self.cancel_intent()
        before = self.facts()
        result = await self.make_cancellation().settle_cancel(self.identity,
            expected_run_version=before["run"]["version"])
        after = self.facts()
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(after["workspace_claims"], [])
        self.assertEqual(after["run_backend_owners"], before["run_backend_owners"])
        self.assertEqual(after["unstarted_recoveries"], [])
        for key in ("execution_epoch", "worker_id", "pause_status", "pause_generation", "cancel_requested_at",
                    "graph_thread_id", "received_input_seq", "applied_input_seq", "context_revision"):
            self.assertEqual(after["run"][key], before["run"][key])
        entry = after["run_input_entries"][0]
        self.assertEqual((entry["status"], entry["not_applied_reason"]), ("not_applied", "RUN_CANCELLED"))
        self.assertEqual(entry["id"], before["run_input_entries"][0]["id"])
        finished = [row for row in after["run_events"] if row["type"] == "run.finished"]
        self.assertEqual(len(finished), 1)
        self.assertEqual(json.loads(finished[0]["payload"])["validation_status"], "not_run")
        messages = [row for row in self.rows("messages") if row["usage_class"] == "run_result"]
        self.assertEqual([row["id"] for row in messages], [result["result_message_id"]])
        for table in ("model_steps", "model_attempts", "tool_calls", "graph_segments", "graph_terminal_retirements"):
            self.assertEqual(self.rows(table), [])
        async with self.saver.hold_absent_thread(self.identity.graph_thread_id):
            pass
        artifacts, receipts = self.rows("artifacts"), self.rows("command_receipts")
        with patch.object(self.probe, "inspect", side_effect=AssertionError("No new death proof on receipt replay")), \
                patch.object(self.store, "publish_raw", side_effect=AssertionError("No new original")):
            self.assertEqual(await self.make_cancellation().settle_cancel(self.identity,
                expected_run_version=before["run"]["version"]), result)
        self.assertEqual(self.facts(), after)
        self.assertEqual(self.rows("artifacts"), artifacts)
        self.assertEqual(self.rows("command_receipts"), receipts)

    async def test_live_original_and_missing_intent_do_not_prove_safe_cancel(self):
        child = await self.launch_original("released_alive")
        await self.open_current()
        before = self.facts()
        with self.assertRaisesRegex(AdmissionDenied, "CANCELLATION_INTENT_REQUIRED"):
            await self.make_cancellation().settle_cancel(self.identity, expected_run_version=before["run"]["version"])
        self.assertEqual(self.facts(), before)
        self.cancel_intent()
        before = self.facts()
        with self.assertRaisesRegex(AdmissionDenied, "RECOVERY_ORIGINAL_OWNER_NOT_EXITED"):
            await self.make_cancellation().settle_cancel(self.identity, expected_run_version=before["run"]["version"])
        self.assertEqual(self.facts(), before)
        await self.stop_child(child)
        self.assertEqual((await self.make_cancellation().settle_cancel(self.identity,
            expected_run_version=before["run"]["version"]))["status"], "cancelled")

    async def test_deadline_does_not_replace_existing_cancellation(self):
        await self.dead_original()
        self.cancel_intent()
        before = self.facts()
        deadline = before["run_configurations"][0]["deadline_at"]
        self.scheduler.clock = lambda: datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        result = await self.make_cancellation().settle_cancel(self.identity, expected_run_version=before["run"]["version"])
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(self.facts()["run"]["cancel_requested_at"], before["run"]["cancel_requested_at"])

    async def test_reserved_graph_history_is_not_absence(self):
        await self.dead_original("reserved")
        self.cancel_intent()
        before = self.facts()
        with self.assertRaisesRegex(AdmissionDenied, "RECOVERY_EXECUTION_HISTORY_PRESENT"):
            await self.make_cancellation().settle_cancel(self.identity, expected_run_version=before["run"]["version"])
        self.assertEqual(self.facts(), before)

    async def test_orphan_checkpoint_writes_are_not_safe_zero_history(self):
        await self.dead_original()
        self.cancel_intent()
        await self.saver.aput_writes({"configurable": {"thread_id": self.identity.graph_thread_id,
            "checkpoint_ns": "child:task", "checkpoint_id": "orphan"}}, [("result", "unknown")], "task")
        before = self.facts()
        with self.assertRaisesRegex(RuntimeError, "contains checkpoints or writes"):
            await self.make_cancellation().settle_cancel(self.identity, expected_run_version=before["run"]["version"])
        self.assertEqual(self.facts(), before)

    async def test_terminal_transaction_failure_rolls_back_and_retries_same_original(self):
        await self.dead_original()
        InputService(self.scheduler, self.store).guidance(self.run_id,
            {"kind": "guidance", "text": "Preserved through rollback"}, idempotency_key="guidance")
        self.cancel_intent()
        before = self.facts()
        create = MessageRepository.create
        observed = []

        def failed_create(repository, tx, document):
            result = create(repository, tx, document)
            if document["usage_class"] == "run_result":
                self.assertEqual(tx.execute("SELECT status FROM runs WHERE id=?", (self.run_id,)).fetchone()[0], "cancelled")
                self.assertIsNotNone(tx.execute("SELECT id FROM messages WHERE id=?", (document["id"],)).fetchone())
                observed.append(document["id"])
                raise StorageError("terminal commit failed")
            return result

        with patch.object(MessageRepository, "create", new=failed_create):
            with self.assertRaisesRegex(StorageError, "terminal commit failed"):
                await self.make_cancellation().settle_cancel(self.identity, expected_run_version=before["run"]["version"])
        self.assertEqual(len(observed), 1)
        self.assertEqual(self.facts(), before)
        self.assertFalse(any(row["id"] == observed[0] for row in self.rows("messages")))
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        revision = self.health.begin_reconcile()
        self.health.finish_reconcile(revision)
        result = await self.make_cancellation().settle_cancel(self.identity, expected_run_version=before["run"]["version"])
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(len([row for row in self.rows("messages") if row["usage_class"] == "run_result"]), 1)

    async def test_same_thread_gate_survives_artifact_wait_and_version_race(self):
        await self.dead_original()
        self.cancel_intent()
        before = self.facts()
        publish = self.store.publish_projection
        held = []

        def raced(*args, **kwargs):
            # Trusted control modifies the business version while artifact I/O is outside its transaction.
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET version=version+1 WHERE id=?", (self.run_id,))
                tx.commit()
            held.append(bool(self.saver._inspections))
            return publish(*args, **kwargs)

        with patch.object(self.store, "publish_projection", side_effect=raced):
            with self.assertRaisesRegex(AdmissionDenied, "RUN_VERSION_CONFLICT"):
                await self.make_cancellation().settle_cancel(self.identity, expected_run_version=before["run"]["version"])
        self.assertEqual(held, [True])
        after = self.facts()
        self.assertEqual(after["run"]["status"], "cancelling")
        self.assertEqual(after["workspace_claims"], before["workspace_claims"])
        self.assertEqual(after["run"]["execution_epoch"], before["run"]["execution_epoch"])
        self.assertEqual((await self.make_cancellation().settle_cancel(self.identity,
            expected_run_version=after["run"]["version"]))["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
