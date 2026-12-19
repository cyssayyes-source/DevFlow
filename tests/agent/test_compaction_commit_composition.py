"""Real A101 commit/graph-save races, without model sending or recovery bypass."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import asdict
from threading import Event
import unittest
from unittest.mock import patch

from langgraph.errors import NodeCancelledError

from devflow.agent.graph_adapter import GraphConflict
from devflow.agent.graph_documents import decode_graph_document
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.control import PauseCommand
from devflow.application.runs.graph import GraphPosition
from devflow.agent.state.logical_model import PreparedLogicalModel
from tests.runtime import test_compaction_model as support


class CompactionCommitCompositionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = support.CompactionModelTests()
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        f.enterAsyncContext = self.enterAsyncContext
        f.setUp()
        self.f = f

    async def asyncSetUp(self):
        await self.f.asyncSetUp()
        self.addAsyncCleanup(self.close_owner)

    async def close_owner(self):
        f = self.f
        f.coordinator.signal_stop(f.identity)
        self.assertTrue(await f.coordinator.drain_for_termination(f.identity, timeout=5))
        self.assertTrue(await f.coordinator.drain_cleanup())

    def step_rows(self):
        result = self.f.rows("model_steps", "model_attempts", "budget_accounts", "compaction_model_requests")
        with self.f.db.snapshot() as connection:
            result["logical_receipts"] = [tuple(row) for row in connection.execute(
                "SELECT rowid,* FROM command_receipts WHERE scope=? ORDER BY rowid",
                ("logical_step:" + self.f.identity.run_id,))]
        return result

    async def checkpoint_rows(self):
        return tuple([tuple(await self.f.saver.conn.execute_fetchall(
            "SELECT * FROM " + table + " ORDER BY rowid")) for table in ("checkpoints", "writes")])

    def segment_row(self, segment):
        with self.f.db.snapshot() as connection:
            row = connection.execute("SELECT * FROM graph_segments WHERE id=?", (segment,)).fetchone()
            self.assertIsNotNone(row)
            return dict(row)

    def assert_retained_run(self, status, pause_status):
        f = self.f
        with f.db.snapshot() as connection:
            run = connection.execute("SELECT status,pause_status,result_message_id FROM runs WHERE id=?",
                                     (f.identity.run_id,)).fetchone()
            self.assertEqual(tuple(run), (status, pause_status, None))
            claim = connection.execute("SELECT c.workspace_id,r.execution_epoch,r.worker_id "
                                       "FROM workspace_claims c JOIN runs r ON r.id=c.run_id WHERE c.run_id=?",
                                       (f.identity.run_id,)).fetchone()
            self.assertEqual(tuple(claim), (f.run["workspace_id"], f.identity.execution_epoch, f.scheduler.worker_id))

    @asynccontextmanager
    async def committed_preparation(self):
        f = self.f
        _, request = await f.register_request()
        origin = await f.at_child("prepare_model_step")
        entered, release = Event(), Event()
        prepared = []
        original = f.active._prepare

        def committed(*args):
            result = original(*args)
            prepared.append(result)
            entered.set()
            if not release.wait(120):
                raise AssertionError("Committed preparation worker was not released")
            return result

        segment = f.segment()
        with patch.object(f.active, "_prepare", side_effect=committed):
            operation = asyncio.create_task(f.coordinator.advance(origin, segment))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 30))
                self.assertEqual(len(prepared), 1)
                self.assertIsInstance(prepared[0], PreparedLogicalModel)
                self.assertEqual(prepared[0], f.logical_receipt(request))
                self.assertEqual((prepared[0].ordinal, prepared[0].request), (1, request.summary_request))
                self.assertEqual(f.accounting()["consumed"]["logical_steps"], 1)
                self.assertEqual(self.segment_row(segment)["status"], "reserved")
                snapshot = await f.driver.graph.aget_state(f.driver.config, subgraphs=True)
                self.assertEqual(f.driver.position_from_snapshot(snapshot), origin)
                self.assertIsNone(snapshot.tasks[0].state.values.get("model_step"))
                self.assertFalse(operation.done())
                f.assert_no_model_send()
                yield request, origin, segment, operation, release, prepared[0]
            finally:
                release.set()
                await asyncio.gather(operation, return_exceptions=True)

    async def test_pause_after_commit_saves_original_step_without_dispatch_or_recount(self):
        f = self.f
        async with self.committed_preparation() as (request, origin, segment, operation, release, prepared):
            fixed, checkpoints = self.step_rows(), await self.checkpoint_rows()
            waiting = asyncio.Event()

            async def wait():
                waiting.set()
                return await asyncio.shield(operation)

            waiter = asyncio.create_task(wait())
            await waiting.wait()
            self.assertFalse(waiter.done())
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            paused = f.scheduler.set_pause(PauseCommand(f.identity.run_id, 0, "committed_summary_pause", "pause"))
            self.assertEqual(paused.pause_status, "requested")
            self.assert_retained_run("running", "requested")
            self.assertEqual(self.step_rows(), fixed)
            self.assertEqual(await self.checkpoint_rows(), checkpoints)
            self.assertFalse(operation.done())
            with self.assertRaisesRegex(AdmissionDenied, "CAPTURE_GRAPH_BUSY"):
                f.coordinator.capture_idle()
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                with f.health.lifecycle.hold_ingress():
                    self.fail("Committed worker lost lifecycle ownership")
            release.set()
            position = await asyncio.wait_for(asyncio.shield(operation), 30)

        self.assertEqual(position.tasks[-1].node, "request_once")
        row = self.segment_row(segment)
        self.assertEqual(row["status"], "settled")
        self.assertEqual(decode_graph_document(row["position"].encode(), expected_type=GraphPosition), position)
        snapshot = await f.driver.graph.aget_state(f.driver.config, subgraphs=True)
        self.assertEqual(snapshot.tasks[0].state.values["model_step"], asdict(prepared.step))
        self.assertEqual(snapshot.values["model_request"], asdict(request.original_request))
        self.assertEqual(self.step_rows(), fixed)
        before = f.rows("graph_segments", "run_events")
        checkpoints = await self.checkpoint_rows()
        self.assertEqual(await f.coordinator.advance(origin, segment), position)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PAUSED"):
            await f.coordinator.advance(position, f.segment())
        self.assertEqual(f.rows(*before), before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(f.logical_receipt(request), prepared)
        self.assert_retained_run("running", "requested")
        self.assertEqual(f.health.snapshot().status, "healthy")
        f.assert_no_model_send()

    async def test_read_owner_cancel_after_commit_preserves_count_and_unknown_replay_barrier(self):
        f = self.f
        async with self.committed_preparation() as (request, origin, segment, operation, release, prepared):
            fixed, checkpoints = self.step_rows(), await self.checkpoint_rows()
            owner, = f.coordinator._runs[f.identity].reads
            for _ in range(2):
                owner.cancel()
                await asyncio.sleep(0)
                self.assertFalse(owner.done())
                self.assertFalse(operation.done())
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_OWNER_ACCESS_BUSY"):
                await f.coordinator.advance(origin, f.segment())
            with self.assertRaisesRegex(AdmissionDenied, "LIFECYCLE_BUSY"):
                with f.health.lifecycle.hold_ingress():
                    self.fail("Cancelled reader abandoned its committed worker")
            self.assertEqual(self.step_rows(), fixed)
            self.assertEqual(await self.checkpoint_rows(), checkpoints)
            release.set()
            with self.assertRaises(NodeCancelledError):
                await asyncio.wait_for(asyncio.shield(operation), 30)
            self.assertTrue(owner.cancelled())

        row = self.segment_row(segment)
        self.assertEqual((row["status"], row["error_code"], row["position"], row["drain"]),
                         ("unknown", "GRAPH_OPERATION_UNVERIFIED", None, None))
        with self.assertRaisesRegex(GraphConflict, "Failed graph task requires runtime reconciliation"):
            await f.driver.inspect()
        snapshot = await f.driver.graph.aget_state(f.driver.config, subgraphs=True)
        current = snapshot
        for expected in origin.tasks:
            self.assertEqual(current.config["configurable"]["checkpoint_id"], expected.checkpoint_id)
            self.assertEqual(current.config["configurable"].get("checkpoint_ns", ""), expected.checkpoint_namespace)
            task, = current.tasks
            self.assertEqual((task.id, task.name), (expected.task_id, expected.node))
            if task.state is not None:
                current = task.state
        self.assertIsNone(current.values.get("model_step"))
        self.assertEqual(f.logical_receipt(request), prepared)
        self.assertEqual(self.step_rows(), fixed)
        self.assert_retained_run("recovering", "active")
        checkpoints = await self.checkpoint_rows()
        history = f.rows("graph_segments", "runs", "workspace_claims", "run_events")
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_SEGMENT_UNSETTLED"):
            await f.coordinator.advance(origin, segment)
        f.coordinator.signal_stop(f.identity)
        self.assertFalse(await f.coordinator.drain_run(f.identity))
        self.assertTrue(await f.coordinator.drain_for_termination(f.identity))
        with f.db.transaction() as tx:
            proof = f.coordinator.terminal_retirement_check(tx, f.identity)
            self.assertEqual(proof["mode"], "terminal_only")
            unknown, = [item for item in proof["segments"] if item.get("status") == "unknown"]
            self.assertEqual(unknown["segment_id"], segment)
            with self.assertRaisesRegex(AdmissionDenied, "GRAPH_RETIREMENT_UNVERIFIED"):
                f.coordinator.retirement_check(tx, f.identity)
        with self.assertRaisesRegex(AdmissionDenied, "GRAPH_DISPATCH_STOPPED"):
            await f.coordinator.advance(origin, f.segment())
        self.assertEqual(f.rows(*history), history)
        self.assertEqual(await self.checkpoint_rows(), checkpoints)
        self.assertEqual(self.step_rows(), fixed)
        self.assertEqual(f.health.snapshot().status, "healthy")
        f.assert_no_model_send()


if __name__ == "__main__":
    unittest.main()
