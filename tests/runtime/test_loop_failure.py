"""Typed loop refusal settles only with the original graph and logical receipt."""

import asyncio
from dataclasses import asdict, replace
import sqlite3
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.active_time import RunActiveTime
from devflow.runtime.activity import RunActivityService
from devflow.runtime.cancellation import RunCancellationService
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.failure import RunFailureService
from devflow.application.common.errors import AdmissionDenied
from devflow.runtime.ports.agent import ModelOutcome
from devflow.application.common.errors import StorageError
from tests.runtime import test_attempt_agent_runtime as support


setUpModule = support.setUpModule


class LoopFailureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = support.AttemptAgentRuntimeTests()
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        f.setUp()
        self.f, self.now = f, 100_000_000_000

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        f = self.f
        context = open_checkpoint_store(f.path)
        f.saver = await context.__aenter__()
        self.addAsyncCleanup(context.__aexit__, None, None, None)
        f.coordinator = GraphCoordinator(f.scheduler, f.driver_factory, human=f.human,
            inputs=f.runtime.inputs, loop_limit_reader=StoppedModelLoopReader)
        self.timer = RunActiveTime(f.scheduler, monotonic_ns=lambda: self.now)
        self.activity = RunActivityService(f.scheduler, self.timer, coordinator=f.coordinator,
            models=f.gateway, tools=f.tool_gateway)
        self.timer.configure(f.identity)
        self.addAsyncCleanup(f.close_graph)
        f.position = await f.coordinator.start(f.identity, f.segment(), {
            "identity": asdict(f.identity), "trigger_ref": "loop_trigger",
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
        })
        self.failure = RunFailureService(f.scheduler, f.store, coordinator=f.coordinator,
            models=f.gateway, tools=f.tool_gateway, projection_policy=f.display.policy)

    async def at_limit(self, *, unsent=True):
        f = self.f

        async def refuse(identity, step):
            await f.coordinator.verify_prepared_step(identity, step)
            return ModelOutcome(step.model_step_id, "stale", error_code="FIXTURE_UNSENT_STALE")

        if unsent:
            with patch.object(f.runtime, "request_model_once", side_effect=refuse):
                await f.until(lambda p: p.next_nodes == ("loop_limit_gate",))
            self.assertEqual((f.requests, f.credential_reads), ([], []))
        else:
            await f.until(lambda p: p.next_nodes == ("loop_limit_gate",))
        return f.position

    def retained(self):
        with self.f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims WHERE run_id='loop'").fetchone()[0], 1)
            self.assertIsNone(db.execute("SELECT result_message_id FROM runs WHERE id='loop'").fetchone()[0])
            self.assertEqual(db.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 0)

    def rows(self):
        return tuple(self.f.rows(table) for table in (
            "runs", "run_events", "command_receipts", "model_steps", "model_attempts", "workspace_claims"))

    async def test_actual_requests_limit_terminal_rollback_and_original_retry(self):
        f = self.f
        position = await self.at_limit(unsent=False)
        self.assertEqual([role for role, _ in f.requests], ["planner", "actor"])
        account = f.accounting()
        self.assertEqual((account["consumed"]["logical_steps"], account["consumed"]["model_attempts"],
                          account["consumed"]["tokens"]), (2, 2, 40))
        checkpoints = await f.checkpoint_rows()
        intent = await self.failure.request_loop_failure(position)
        self.assertEqual(intent["origin"]["error_code"], "MODEL_LOOP_LIMIT_REACHED")
        self.assertIn(f.identity, f.gateway._stopped)
        self.retained()
        original = self.failure.messages.create

        def fail_after_write(tx, message):
            original(tx, message)
            tx.execute("SELECT * FROM loop_terminal_missing_table").fetchall()

        self.now += 4_000_000_000
        with patch.object(self.failure.messages, "create", side_effect=fail_after_write):
            with self.assertRaises(sqlite3.OperationalError):
                await self.failure.settle_failure(f.identity, timeout=20)
        self.retained()
        self.assertEqual(f.health.snapshot().status, "storage_fault")
        self.assertEqual([row for row in f.rows("messages") if row["usage_class"] == "run_result"], [])
        self.assertEqual(await self.failure.request_loop_failure(position), intent)
        result = await self.failure.settle_failure(f.identity, timeout=20)
        self.assertEqual(result["status"], "failed")
        with f.db.snapshot() as db:
            self.assertEqual(tuple(db.execute("SELECT status,stop_reason FROM runs WHERE id='loop'").fetchone()),
                             ("failed", "MODEL_LOOP_LIMIT_REACHED"))
            finished = db.execute("SELECT payload FROM run_events WHERE type='run.finished'").fetchone()
            self.assertEqual(loads(finished[0])["validation_status"], "not_run")
            self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE usage_class='run_result'").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM run_events WHERE type='run.finished'").fetchone()[0], 1)
        self.assertEqual(f.accounting()["consumed"]["active_seconds"], 4)
        before = self.rows(), f.rows("artifacts"), f.accounting()
        with patch.object(f.coordinator, "inspect_model_loop_limit", side_effect=AssertionError("Replayed graph")), \
                patch.object(self.timer, "_clock", side_effect=AssertionError("Recharged terminal")):
            self.assertEqual(await self.failure.request_loop_failure(position), intent)
            self.assertEqual(await self.failure.settle_failure(f.identity), result)
        self.assertEqual((self.rows(), f.rows("artifacts"), f.accounting()), before)
        self.assertEqual(await f.checkpoint_rows(), checkpoints)
        self.assertEqual((len(f.requests), len(f.credential_reads)), (2, 2))

    async def test_current_position_and_original_reader_required_before_stop(self):
        f = self.f
        before = self.rows()
        with self.assertRaises(ValueError):
            await self.failure.request_loop_failure(f.position)
        self.assertEqual(self.rows(), before)
        position = await self.at_limit()
        before, checkpoints = self.rows(), await f.checkpoint_rows()
        with patch.object(f.coordinator, "_loop_limit_reader", None):
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_LOOP_LIMIT_READER_REQUIRED"):
                await self.failure.request_loop_failure(position)
        with self.assertRaises(AdmissionDenied):
            await self.failure.request_loop_failure(replace(position, checkpoint_id="foreign_checkpoint"))
        self.assertEqual(self.rows(), before)
        self.assertEqual(await f.checkpoint_rows(), checkpoints)
        self.assertNotIn(f.identity, f.gateway._stopped)
        self.assertEqual(f.health.snapshot().status, "healthy")

    async def test_missing_logical_receipt_faults_before_failure_intent(self):
        f = self.f
        position = await self.at_limit()
        proof = await f.coordinator.inspect_model_loop_limit(position)
        with f.db.transaction() as tx:
            tx.execute("DELETE FROM command_receipts WHERE scope='logical_step:loop' AND idempotency_key=?",
                       (proof.limit.request.request_id,))
            tx.commit()
        with self.assertRaisesRegex(StorageError, "LOGICAL_MODEL_RECEIPT_CORRUPT"):
            await self.failure.request_loop_failure(position)
        self.assertEqual(f.health.snapshot().status, "storage_fault")
        self.assertTrue(f.coordinator._closed and f.gateway._closed and f.tool_gateway._closed)
        self.assertFalse(any(row["scope"] == "failure:loop" for row in f.rows("command_receipts")))
        self.retained()

    async def test_cancellation_has_priority_over_original_limit_intent(self):
        f = self.f
        position = await self.at_limit()
        await self.failure.request_loop_failure(position)
        cancel = RunCancellationService(f.scheduler, f.store, coordinator=f.coordinator,
            models=f.gateway, tools=f.tool_gateway, projection_policy=f.display.policy)
        with f.db.snapshot() as db:
            version = db.execute("SELECT version FROM runs WHERE id='loop'").fetchone()[0]
        command = cancel.request_cancel(f.identity, expected_run_version=version, idempotency_key="cancel_limit")
        with self.assertRaisesRegex(AdmissionDenied, "FAILURE_INTENT_REQUIRED"):
            await self.failure.settle_failure(f.identity)
        result = await cancel.settle_cancel(f.identity, command_id=command["command_id"], timeout=20)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(len([row for row in f.rows("run_events") if row["type"] == "run.finished"]), 1)
        self.assertEqual(f.rows("workspace_claims"), [])

    async def test_passive_settlement_cancel_retains_original_task_and_claim(self):
        f = self.f
        position = await self.at_limit()
        await self.failure.request_loop_failure(position)
        entered, release = asyncio.Event(), asyncio.Event()
        original = f.coordinator.drain_for_termination

        async def delayed(*args):
            entered.set()
            await release.wait()
            return await original(*args)

        with patch.object(f.coordinator, "drain_for_termination", side_effect=delayed):
            waiter = asyncio.create_task(self.failure.settle_failure(f.identity, timeout=20))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                task = self.failure._settlements[f.identity]
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
                self.assertFalse(task.done())
                self.retained()
            finally:
                release.set()
                result = await self.failure.settle_failure(f.identity, timeout=20)
                await asyncio.gather(waiter, return_exceptions=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(f.rows("workspace_claims"), [])

    async def test_corrupt_retained_intent_faults_before_settlement(self):
        f = self.f
        await self.failure.request_loop_failure(await self.at_limit())
        with f.db.transaction() as tx:
            tx.execute("UPDATE command_receipts SET response_body='[]' WHERE scope='failure:loop'")
            tx.commit()
        with self.assertRaisesRegex(StorageError, "FAILURE_RECEIPT_CORRUPT"):
            await self.failure.settle_failure(f.identity)
        self.assertEqual(f.health.snapshot().status, "storage_fault")
        self.assertEqual(self.failure._settlements, {})
        self.retained()
