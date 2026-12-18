"""Closed lifecycle ingress must retain original saved graph confirmations."""

import asyncio
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_documents import decode_graph_document
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.graph import AppliedInputs
from tests.integration.test_run_supervision import SupervisorFixture
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class LifecycleReceiptTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_agent()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()

    def business_facts(self):
        with self.db.snapshot() as connection:
            return {table: [dict(row) for row in connection.execute("SELECT * FROM " + table + " ORDER BY rowid")]
                for table in ("runs", "graph_segments", "input_applications", "run_input_entries",
                              "run_events", "workspace_claims", "messages")}

    async def checkpoint_facts(self):
        result = {}
        for table in ("checkpoints", "writes"):
            async with self.saver.conn.execute("SELECT * FROM " + table + " ORDER BY rowid") as cursor:
                result[table] = await cursor.fetchall()
        return result

    async def verify_confirmation(self, *, terminal):
        self.runtime.inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Keep the original saved input"},
            idempotency_key="saved_input")
        batch = self.runtime.inputs.prepare_application(self.identity, self.position)
        self.assertIsNotNone(batch)
        segment_id = self.segment()
        with patch.object(self.runtime.inputs, "confirm_application", side_effect=RuntimeError("lost confirmation")):
            with self.assertRaisesRegex(RuntimeError, "lost confirmation"):
                await self.coordinator.apply_inputs(self.position, segment_id, batch)
        saved = await self.driver.inspect()
        self.coordinator.signal_stop(self.identity)
        drain = self.coordinator.drain_for_termination if terminal else self.coordinator.drain_run
        self.assertTrue(await drain(self.identity))
        confirm = self.coordinator.confirm_for_termination if terminal else self.coordinator.confirm_retired
        before, checkpoints = self.business_facts(), await self.checkpoint_facts()
        application = next(row for row in before["input_applications"] if row["id"] == batch.batch_id)
        self.assertEqual((application["status"], application["dispatch_segment_id"]), ("prepared", segment_id))
        segment = next(row for row in before["graph_segments"] if row["id"] == segment_id)
        self.assertEqual(segment["status"], "settled")
        self.assertTrue(checkpoints["checkpoints"])

        self.health.hold("b-lifecycle-review")
        try:
            with self.health.lifecycle.hold_ingress() as proof:
                proof.require_held()
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_INGRESS_CLOSED"):
                    confirm(self.identity)
                proof.require_held()
                self.assertEqual(self.business_facts(), before)
                self.assertEqual(await self.checkpoint_facts(), checkpoints)

            # Reconcile only the captured receipt; no new graph operation is needed.
            with patch.object(self.coordinator, "advance", side_effect=AssertionError("new graph step")), \
                    patch.object(self.coordinator, "resume", side_effect=AssertionError("new resume")), \
                    patch.object(self.coordinator, "apply_inputs", side_effect=AssertionError("new input application")):
                confirm(self.identity)
                confirmed = self.business_facts()
                confirm(self.identity)
                self.assertEqual(self.business_facts(), confirmed)
            application = next(row for row in confirmed["input_applications"] if row["id"] == batch.batch_id)
            self.assertEqual((application["status"], application["dispatch_segment_id"]), ("confirmed", segment_id))
            evidence = decode_graph_document(application["evidence"].encode(), expected_type=AppliedInputs)
            self.assertEqual((evidence.position, evidence.batch), (saved, batch))
            self.assertEqual(len([row for row in confirmed["run_events"] if row["type"] == "input.applied"]), 1)
            self.assertEqual(confirmed["workspace_claims"], before["workspace_claims"])
            self.assertEqual(confirmed["graph_segments"], before["graph_segments"])
            self.assertEqual(await self.checkpoint_facts(), checkpoints)
            self.assertEqual(await self.driver.inspect(), saved)
            self.assertEqual(self.requests, [])
            self.assertEqual(self.credential_reads, [])
        finally:
            self.health.release("b-lifecycle-review")

    async def test_strict_retired_confirmation_waits_for_ingress_release(self):
        await self.verify_confirmation(terminal=False)

    async def test_terminal_confirmation_waits_for_ingress_release(self):
        await self.verify_confirmation(terminal=True)


class SupervisorLifecycleReceiptTests(SupervisorFixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        await self.watch()

    async def test_original_watcher_settlement_confirms_saved_input_with_ingress_closed(self):
        self.runtime.inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Keep the saved input"},
            idempotency_key="watcher_saved_input")
        batch = self.runtime.inputs.prepare_application(self.identity, self.position)
        self.assertIsNotNone(batch)
        segment_id = self.segment()
        with patch.object(self.runtime.inputs, "confirm_application", side_effect=RuntimeError("lost confirmation")):
            with self.assertRaisesRegex(RuntimeError, "lost confirmation"):
                await self.coordinator.apply_inputs(self.position, segment_id, batch)
        saved = await self.driver.inspect()
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM input_applications WHERE id=?",
                (batch.batch_id,)).fetchone()[0], "prepared")
        self.health.hold("b-watcher-receipt")
        try:
            with self.health.lifecycle.hold_ingress() as proof:
                proof.require_held()
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_INGRESS_CLOSED"):
                    self.coordinator.confirm_for_termination(self.identity)
                self.at(600)
                await asyncio.wait_for(self.supervisor.wait(), 15)
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_INGRESS_CLOSED"):
                    self.coordinator.confirm_for_termination(self.identity)
                # Completion removes the original watcher, invalidating this snapshot.
                with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_HOLD_UNVERIFIED"):
                    proof.require_held()
            with self.db.snapshot() as connection:
                application = connection.execute("SELECT * FROM input_applications WHERE id=?", (batch.batch_id,)).fetchone()
                self.assertEqual((application["status"], application["dispatch_segment_id"]), ("confirmed", segment_id))
                evidence = decode_graph_document(application["evidence"].encode(), expected_type=AppliedInputs)
                self.assertEqual((evidence.position, evidence.batch), (saved, batch))
                self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='input.applied'").fetchone()[0], 1)
                self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='input.not_applied'").fetchone()[0], 0)
                finished = connection.execute("SELECT payload FROM run_events WHERE type='run.finished'").fetchall()
                self.assertEqual(len(finished), 1)
                self.assertEqual((loads(finished[0][0])["status"], loads(finished[0][0])["validation_status"]), ("failed", "not_run"))
                run = connection.execute("SELECT * FROM runs WHERE id=?", (self.run["id"],)).fetchone()
                self.assertEqual(run["stop_reason"], "RUN_ACTIVE_TIME_EXCEEDED")
                self.assertIsNone(run["cancel_requested_at"])
                self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(await self.driver.inspect(), saved)
            self.assertEqual(self.requests, [])
            self.assertEqual(self.credential_reads, [])
        finally:
            self.health.release("b-watcher-receipt")


if __name__ == "__main__":
    unittest.main()
