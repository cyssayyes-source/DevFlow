"""Actual capacity refusal becomes failed only with original execution retirement."""

import asyncio
import copy
import json
import sqlite3
import unittest
from unittest.mock import AsyncMock, patch

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.api.desktop import DrainFacts
from devflow.context.builder import ContextError
from devflow.runtime.approval_display import ApprovalRedactionPolicy
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.desktop_runtime import DesktopLifecycle
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.failure import RunFailureService
from devflow.infrastructure.sqlite.repositories.graph_segments import UNRETIRED_GRAPH_SEGMENTS
from devflow.infrastructure.sqlite.repositories.run_cancellation import shutdown_clear
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.common.errors import StorageError
from tests.context.test_facade_capacity import FacadeCapacityContract
from tests.integration.test_graph_retirement import checkpoint_counts, initial
from tests.runtime.test_agent_runtime import AgentRuntimeFixture


class RunFailureTests(AgentRuntimeFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        FacadeCapacityContract.setUp(self)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        await self.open_graph()
        self.failure = self.make_failure()

    def make_failure(self, coordinator=None):
        return RunFailureService(self.scheduler, self.store, coordinator=coordinator or self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("failure-v1", 1))

    async def refuse(self):
        with self.assertRaisesRegex(ContextError, "Mandatory context or replay units exceed"):
            for _ in range(8):
                await self.next_segment()
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))

    def counts(self):
        with self.db.snapshot() as connection:
            return tuple(connection.execute("SELECT (SELECT count(*) FROM messages),"
                "(SELECT count(*) FROM run_events),(SELECT count(*) FROM artifacts),"
                "(SELECT count(*) FROM command_receipts),(SELECT count(*) FROM graph_terminal_retirements)").fetchone())

    async def test_capacity_failure_atomic_result_retirement_and_lifecycle_without_replay(self):
        await self.refuse()
        writes = await checkpoint_counts(self.saver)
        with self.db.snapshot() as connection:
            segments = [dict(row) for row in connection.execute("SELECT * FROM graph_segments ORDER BY rowid")]
            self.assertEqual(len(connection.execute(UNRETIRED_GRAPH_SEGMENTS).fetchall()), 1)
            self.assertFalse(shutdown_clear(connection))
        intent = self.failure.request_failure(self.identity)
        with patch.object(self.coordinator, "_factory", side_effect=AssertionError("no new driver")):
            result = await self.failure.settle_failure(self.identity)
        self.assertEqual(result["status"], "failed")
        with self.db.snapshot() as connection:
            run = connection.execute("SELECT * FROM runs WHERE id=?", (self.identity.run_id,)).fetchone()
            self.assertEqual((run["status"], run["stop_reason"], run["cancel_requested_at"]),
                             ("failed", "CONTEXT_LIMIT_EXCEEDED", None))
            self.assertEqual(run["result_message_id"], result["result_message_id"])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual([dict(row) for row in connection.execute("SELECT * FROM graph_segments ORDER BY rowid")], segments)
            self.assertEqual(connection.execute(UNRETIRED_GRAPH_SEGMENTS).fetchall(), [])
            self.assertTrue(shutdown_clear(connection))
            receipt = connection.execute("SELECT * FROM graph_terminal_retirements").fetchone()
            self.assertEqual((receipt["evidence_ref"], receipt["result_message_id"]),
                             (result["evidence_ref"], result["result_message_id"]))
            proof = loads(receipt["proof"])
            self.assertEqual(proof["failure_code"], "CONTEXT_LIMIT_EXCEEDED")
            self.assertTrue(proof["drain"]["value"]["writers_stopped"])
            self.assertEqual(proof["drain"]["value"]["pending_writes"], 0)
            finished = connection.execute("SELECT payload FROM run_events WHERE type='run.finished'").fetchall()
            self.assertEqual(len(finished), 1)
            self.assertEqual(loads(finished[0][0])["validation_status"], "not_run")
        before = self.counts()
        self.assertEqual(self.failure.request_failure(self.identity), intent)
        self.assertEqual(await self.make_failure().settle_failure(self.identity), result)
        self.assertEqual(self.counts(), before)
        self.assertEqual(await checkpoint_counts(self.saver), writes)
        self.assertFalse(await self.coordinator.drain_run(self.identity))
        async def stopped():
            return DrainFacts(True, True, True, True, True, True, True)
        lifecycle = DesktopLifecycle(self.db, self.health, self.lease, stopped, instance_id="failed-run-lifecycle")
        lifecycle._record_shutdown(await stopped())
        self.assertTrue(lifecycle.shutdown_evidence("check").drain.reservations_settled)
        for sql in ("UPDATE graph_terminal_retirements SET worker_id='changed'", "DELETE FROM graph_terminal_retirements",
                    "UPDATE graph_segments SET status='settled' WHERE status='unknown'"):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError), self.db.transaction() as tx:
                tx.execute(sql)
        other = self.scheduler.schedule(self.new_run("third")["id"])
        self.scheduler.reserve(other, segment_id="new-work", operation="start", request={"initial": initial(other)})

    async def test_missing_cause_or_fresh_owner_cannot_fail_a_run(self):
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_CAUSE_UNVERIFIED"):
            self.failure.request_failure(self.identity)
        await self.refuse()
        foreign = self.make_failure(GraphCoordinator(self.scheduler, lambda identity: self.fail("no fresh proof")))
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_CAUSE_UNVERIFIED"):
            foreign.request_failure(self.identity)
        self.failure.request_failure(self.identity)
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_CAUSE_UNVERIFIED"):
            await foreign.settle_failure(self.identity)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_terminal_retirements").fetchone()[0], 0)

    async def test_invalid_persistent_stop_proof_rolls_back_terminal_commit(self):
        await self.refuse()
        self.failure.request_failure(self.identity)
        for mutation in ("missing", "writers", "identity", "pending"):
            def invalid(tx, identity, evidence_ref, result_message_id, now):
                facts = self.coordinator.terminal_retirement_check(tx, identity)
                proof = copy.deepcopy(next(item for item in facts["segments"] if item.get("status") == "unknown"))
                segment_id, request_hash = proof["segment_id"], proof["request_hash"]
                if mutation == "missing":
                    proof = {}
                elif mutation == "writers":
                    proof["drain"]["value"]["writers_stopped"] = False
                elif mutation == "identity":
                    proof["drain"]["value"]["identity"]["graph_thread_id"] = "foreign"
                else:
                    proof["drain"]["value"]["pending_writes"] = 1
                tx.execute("INSERT INTO graph_terminal_retirements VALUES (?,?,?,?,?,?,?,?,?)", (
                    segment_id, identity.run_id, identity.execution_epoch, self.scheduler.worker_id,
                    request_hash, evidence_ref, result_message_id, json.dumps(proof), now))
            with self.subTest(mutation=mutation), patch.object(self.coordinator, "record_terminal_retirement", side_effect=invalid):
                with self.assertRaises(sqlite3.IntegrityError):
                    await self.failure.settle_failure(self.identity)
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM graph_terminal_retirements").fetchone()[0], 0)
                self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
                self.assertIsNone(connection.execute("SELECT result_message_id FROM runs").fetchone()[0])
        self.assertEqual((await self.failure.settle_failure(self.identity))["status"], "failed")

    async def test_terminal_failure_rolls_back_retirement_inputs_result_and_claim_then_retries(self):
        await self.refuse()
        self.runtime.inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Retain the original input"}, idempotency_key="guidance")
        self.scheduler.set_pause(PauseCommand(self.run["id"], 0, "pause", "pause"))
        self.failure.request_failure(self.identity)
        original = self.coordinator.record_terminal_retirement
        def fail_after_retirement(*args, **kwargs):
            original(*args, **kwargs)
            raise sqlite3.OperationalError("terminal commit fault")
        with patch.object(self.coordinator, "record_terminal_retirement", side_effect=fail_after_retirement):
            with self.assertRaisesRegex(sqlite3.OperationalError, "terminal commit fault"):
                await self.failure.settle_failure(self.identity)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM run_input_entries").fetchone()[0], "received")
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_terminal_retirements").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
            self.assertIsNone(connection.execute("SELECT result_message_id FROM runs").fetchone()[0])
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        await self.failure.settle_failure(self.identity)
        with self.db.snapshot() as connection:
            row = connection.execute("SELECT status,not_applied_reason FROM run_input_entries").fetchone()
            self.assertEqual(tuple(row), ("not_applied", "RUN_FAILED"))
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_terminal_retirements").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT pause_status FROM runs").fetchone()[0], "requested")

    async def test_storage_failure_during_intent_still_stops_original_owners(self):
        await self.refuse()
        with patch.object(self.db, "transaction", side_effect=StorageError("cannot persist")):
            with self.assertRaises(StorageError):
                self.failure.request_failure(self.identity)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        self.assertTrue(self.coordinator._runs[self.identity].closed)
        with self.db.snapshot() as connection:
            self.assertIsNone(connection.execute("SELECT stop_reason FROM runs").fetchone()[0])
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)

    async def test_storage_fault_while_recording_uncertain_stop_also_closes_health(self):
        await self.refuse()
        self.failure.request_failure(self.identity)
        original, reads = self.failure._run, 0
        def broken_recovery(tx, identity):
            nonlocal reads
            reads += 1
            if reads == 2:
                tx.execute("SELECT * FROM missing_failure_evidence")
            return original(tx, identity)
        with patch.object(self.gateway, "drain_run", new=AsyncMock(return_value=False)), \
                patch.object(self.failure, "_run", side_effect=broken_recovery):
            with self.assertRaisesRegex(sqlite3.OperationalError, "missing_failure_evidence"):
                await self.failure.settle_failure(self.identity)
        self.assertEqual(self.health.snapshot().status, "storage_fault")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertIsNone(connection.execute("SELECT result_message_id FROM runs").fetchone()[0])
        self.assertEqual((await self.failure.settle_failure(self.identity))["status"], "failed")

    async def test_manual_controls_after_failure_intent_are_refused(self):
        await self.refuse()
        self.failure.request_failure(self.identity)
        publish = self.store.publish_projection
        def changed(*args, **kwargs):
            for action in ("pause", "continue"):
                with self.assertRaisesRegex(AdmissionDenied, "RUN_STOPPING"):
                    self.scheduler.set_pause(PauseCommand(self.run["id"], 0, action, action))
            return publish(*args, **kwargs)
        with patch.object(self.store, "publish_projection", side_effect=changed):
            self.assertEqual((await self.failure.settle_failure(self.identity))["status"], "failed")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.pause_requested'").fetchone()[0], 0)

    async def test_cancel_wins_over_failure_without_fabricating_failed_result(self):
        await self.refuse()
        cancellation = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("cancel-v1", 1))
        self.failure.request_failure(self.identity)
        cancellation.request_cancel(self.identity, expected_run_version=self.service.get(self.run["id"])["version"],
                                    idempotency_key="cancel")
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_INTENT_REQUIRED"):
            await self.failure.settle_failure(self.identity)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)
        result = await cancellation.settle_cancel(self.identity, command_id="cancel")
        self.assertEqual(result["status"], "cancelled")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_terminal_retirements").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT status FROM graph_segments WHERE status='unknown'").fetchone()[0], "unknown")

    async def test_cancel_after_evidence_registration_wins_at_final_failure_barrier(self):
        await self.refuse()
        cancellation = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("cancel-v1", 1))
        self.failure.request_failure(self.identity)
        publish = self.store.publish_projection
        def cancelled(*args, **kwargs):
            cancellation.request_cancel(self.identity, expected_run_version=self.service.get(self.run["id"])["version"],
                                        idempotency_key="late-cancel")
            return publish(*args, **kwargs)
        with patch.object(self.store, "publish_projection", side_effect=cancelled):
            with self.assertRaisesRegex(AdmissionDenied, "FAILURE_INTENT_REQUIRED"):
                await self.failure.settle_failure(self.identity)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_terminal_retirements").fetchone()[0], 0)
            self.assertIsNone(connection.execute("SELECT result_message_id FROM runs").fetchone()[0])
        self.assertEqual((await cancellation.settle_cancel(self.identity, command_id="late-cancel"))["status"], "cancelled")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)

    async def test_saved_input_with_lost_graph_receipt_remains_application_unconfirmed(self):
        self.runtime.inputs.guidance(self.run["id"], {"kind": "guidance", "text": "Keep this unconfirmed input"}, idempotency_key="lost")
        batch = self.runtime.inputs.prepare_application(self.identity, self.position)
        original = DurableGraphAdapter.apply_inputs
        saved, release, receipts = asyncio.Event(), asyncio.Event(), []
        async def saved_without_reply(driver, expected, received):
            receipt = await original(driver, expected, received)
            receipts.append(receipt)
            saved.set()
            await release.wait()
            return receipt
        with patch.object(DurableGraphAdapter, "apply_inputs", new=saved_without_reply):
            task = asyncio.create_task(self.coordinator.apply_inputs(self.position, self.segment(), batch))
            try:
                await asyncio.wait_for(saved.wait(), 5)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)
        snapshot = await self.driver.graph.aget_state(self.driver.config)
        self.assertEqual(snapshot.values["input_cursor"]["applied_input_seq"], batch.to_seq)
        writes = await checkpoint_counts(self.saver)
        cancellation = RunCancellationService(self.scheduler, self.store, coordinator=self.coordinator,
            models=self.gateway, tools=self.tool_gateway, projection_policy=ApprovalRedactionPolicy("cancel-v1", 1))
        cancellation.request_cancel(self.identity, expected_run_version=self.service.get(self.run["id"])["version"],
                                    idempotency_key="cancel-unconfirmed")
        with patch.object(self.coordinator, "apply_inputs", side_effect=AssertionError("no new input write")):
            await cancellation.settle_cancel(self.identity, command_id="cancel-unconfirmed")
        with self.db.snapshot() as connection:
            application = connection.execute("SELECT * FROM input_applications WHERE id=?", (batch.batch_id,)).fetchone()
            self.assertEqual(application["status"], "abandoned")
            self.assertEqual(loads(application["evidence"])["reason"], "APPLICATION_UNCONFIRMED")
            entry = connection.execute("SELECT status,not_applied_reason FROM run_input_entries").fetchone()
            self.assertEqual(tuple(entry), ("not_applied", "APPLICATION_UNCONFIRMED"))
            self.assertEqual(connection.execute("SELECT applied_input_seq FROM runs").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM graph_terminal_retirements").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
        with self.assertRaises(AdmissionDenied):
            self.runtime.inputs.confirm_application(self.identity, receipts[0], application["dispatch_segment_id"])
        self.assertEqual(await checkpoint_counts(self.saver), writes)
        self.assertEqual((self.requests, self.credential_reads, self.transports), ([], [], []))


if __name__ == "__main__":
    unittest.main()
