"""A70 preparation receipts consumed by the real coordinator and B98 root graph.

Only request_once returns a controlled unsent stale outcome. These tests do not
claim model-attempt accounting, production loop-only creation or termination.
"""

import asyncio
from dataclasses import asdict
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import decode_graph_document
from devflow.agent.logical_model import preparation
from devflow.agent.logical_run import compile_logical_run_graph
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.ports.agent import ModelOutcome
from devflow.runtime.ports.graph import GraphPosition
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_logical_preparation as source_support


class UnsentRuntime:
    def __init__(self, fixture):
        self.fixture = fixture
        self.unsent = []
        self.preparations = []

    def __getattr__(self, name):
        return getattr(self.fixture.runtime, name)

    async def prepare_logical_model_step(self, identity, request):
        before = self.fixture.counts()
        result = await self.fixture.runtime.prepare_logical_model_step(identity, request)
        self.preparations.append((before, result, self.fixture.counts()))
        return result

    async def request_model_once(self, identity, step):
        await self.fixture.driver.verify_prepared_step(identity, step)
        self.unsent.append(step)
        return ModelOutcome(step.model_step_id, "stale", error_code="FIXTURE_UNSENT_STALE")

    async def resolve_model_retry(self, *args):
        raise AssertionError("The unsent fixture has no retry or attempt")


class LogicalRuntimeCompositionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Compose A's setup without inheriting or rerunning its transaction suite.
        f = source_support.LogicalPreparationTests("test_original_ordinals_replay_at_limit_without_new_material_or_io")
        f.addCleanup, f.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
        f.setUp()
        self.fixture = f
        self.runtime = UnsentRuntime(f)
        self.sequence = 0
        self.drivers = []
        self.path = f.root / "logical-composition.sqlite3"

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def segment(self):
        self.sequence += 1
        return "logical_consumer_" + str(self.sequence)

    def driver(self, identity):
        f = self.fixture
        graph = compile_logical_run_graph(self.runtime, self.saver,
            logical_runtime=self.runtime, retry_resolver=self.runtime, max_tool_calls=1)
        f.driver = DurableGraphAdapter(graph, self.saver, identity)
        self.drivers.append(f.driver)
        return f.driver

    async def close_graph(self):
        self.assertTrue(await self.coordinator.drain_cleanup())
        for driver in self.drivers:
            proof = await driver.stop_and_drain(timeout=5)
            self.assertTrue(proof.driver_stopped and proof.writers_stopped)

    async def start(self):
        f = self.fixture
        self.coordinator = GraphCoordinator(f.scheduler, self.driver, human=f.human, inputs=f.runtime.inputs)
        with f.db.snapshot() as connection:
            trigger = connection.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?",
                                         (f.identity.run_id,)).fetchone()[0]
        return await self.coordinator.start(f.identity, self.segment(), {
            "identity": asdict(f.identity), "trigger_ref": trigger,
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
        })

    async def until(self, position, predicate):
        for _ in range(40):
            if predicate(position):
                return position
            position = await self.coordinator.advance(position, self.segment())
        self.fail("Actual coordinator did not reach the expected logical boundary")

    def receipts(self):
        f = self.fixture
        with f.db.snapshot() as connection:
            return tuple(dict(row) for row in connection.execute(
                "SELECT * FROM command_receipts WHERE scope=? ORDER BY rowid",
                ("logical_step:" + f.identity.run_id,)))

    async def checkpoint_rows(self):
        return tuple([tuple(await self.saver.conn.execute_fetchall(
            "SELECT * FROM " + table + " ORDER BY rowid")) for table in ("checkpoints", "writes")])

    def assert_original_origins(self):
        f = self.fixture
        with f.db.snapshot() as connection:
            requests = connection.execute("SELECT * FROM agent_role_requests WHERE run_id=? ORDER BY rowid",
                                          (f.identity.run_id,)).fetchall()
            segments = connection.execute("SELECT * FROM graph_segments WHERE run_id=? ORDER BY rowid",
                                          (f.identity.run_id,)).fetchall()
        self.assertTrue(requests)
        for request in requests:
            origin = decode_graph_document(request["origin"].encode(), expected_type=GraphPosition)
            self.assertEqual(origin.identity, f.identity)
            self.assertEqual(origin.next_nodes, ("prepare_role",))
            matches = [row for row in segments if row["operation"] == "advance"
                       and loads(row["request"])["expected"] == loads(request["origin"])]
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]["status"], "settled")
        self.assertTrue(all(row["status"] == "settled" for row in segments))
        return requests

    def assert_no_dispatch_or_terminal(self):
        f = self.fixture
        self.assertEqual((f.requests, f.transports, f.credential_reads), ([], [], []))
        with f.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM model_attempts WHERE run_id=?",
                                               (f.identity.run_id,)).fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls WHERE run_id=?",
                                               (f.identity.run_id,)).fetchone()[0], 0)
            self.assertEqual(tuple(connection.execute("SELECT status,result_message_id FROM runs WHERE id=?",
                                                      (f.identity.run_id,)).fetchone()), ("running", None))
            self.assertEqual(connection.execute("SELECT count(*) FROM workspace_claims WHERE run_id=?",
                                               (f.identity.run_id,)).fetchone()[0], 1)

    async def test_original_preparation_survives_saver_and_facade_reopen_without_recount(self):
        f = self.fixture
        async with open_checkpoint_store(self.path) as self.saver:
            try:
                position = await self.until(await self.start(),
                    lambda value: value.tasks and value.tasks[-1].node == "request_once")
                requests = self.assert_original_origins()
                self.assertEqual(len(requests), 1)
                receipts = self.receipts()
                original = preparation(loads(receipts[0]["response_body"])["preparation"])
                self.assertIsInstance(original, PreparedLogicalModel)
                self.assertEqual(original.ordinal, 1)
                self.assertEqual(original.request.request_id, requests[0]["id"])
                self.assertEqual(f.counts()[:3], (1, 1, 0))
                snapshot = await f.driver.graph.aget_state(f.driver.config, subgraphs=True)
                child = snapshot.tasks[0].state
                self.assertEqual(preparation(child.values["logical_model_preparation"]), original)
                before = f.counts()
                self.assert_no_dispatch_or_terminal()
                checkpoints = await self.checkpoint_rows()
            finally:
                await self.close_graph()
        f.rebuild_runtime()
        async with open_checkpoint_store(self.path) as self.saver:
            reopened = self.driver(f.identity)
            try:
                self.assertEqual(await reopened.inspect(), position)
                with patch.object(f.runtime, "_build", side_effect=AssertionError("Replay rebuilt original context")):
                    self.assertEqual(await f.runtime.prepare_logical_model_step(f.identity, original.request), original)
                self.assertEqual(self.receipts(), receipts)
                self.assertEqual(f.counts(), before)
                self.assertEqual(await self.checkpoint_rows(), checkpoints)
                self.assertEqual(self.runtime.unsent, [])
                self.assert_no_dispatch_or_terminal()
            finally:
                await self.close_graph()

    async def test_original_role_origins_reach_exact_limit_receipt_without_a_third_step(self):
        f = self.fixture
        async with open_checkpoint_store(self.path) as self.saver:
            try:
                position = await self.until(await self.start(), lambda value: value.next_nodes == ("loop_limit_gate",))
                requests = self.assert_original_origins()
                self.assertEqual(len(requests), 3)
                receipts = self.receipts()
                values = [preparation(loads(row["response_body"])["preparation"]) for row in receipts]
                self.assertEqual([value.ordinal for value in values[:2]], [1, 2])
                self.assertEqual([value.step for value in values[:2]], self.runtime.unsent)
                self.assertIsInstance(values[-1], ModelLoopLimit)
                self.assertEqual((values[-1].consumed_loops, values[-1].max_loops), (2, 2))
                self.assertEqual(f.counts()[:3], (2, 3, 0))
                before_limit, prepared_limit, after_limit = self.runtime.preparations[-1]
                self.assertEqual(prepared_limit, values[-1])
                self.assertEqual(after_limit, (2, 3, *before_limit[2:]))
                proof = await StoppedModelLoopReader(f.driver).inspect_model_loop_limit(position)
                self.assertEqual(proof.limit, values[-1])
                self.assertEqual(proof.position, position)
                before = f.counts()
                with patch.object(f.runtime, "_build", side_effect=AssertionError("Limit replay built input")):
                    self.assertEqual(await f.runtime.prepare_logical_model_step(f.identity, proof.limit.request), proof.limit)
                self.assertEqual(f.counts(), before)
                self.assert_no_dispatch_or_terminal()
                checkpoints = await self.checkpoint_rows()
            finally:
                await self.close_graph()
        f.rebuild_runtime()
        async with open_checkpoint_store(self.path) as self.saver:
            reopened = self.driver(f.identity)
            try:
                self.assertEqual(await reopened.inspect(), position)
                stopped = await reopened.stop_and_drain(timeout=5)
                self.assertTrue(stopped.driver_stopped and stopped.writers_stopped)
                again = await StoppedModelLoopReader(reopened).inspect_model_loop_limit(position)
                self.assertEqual(again, proof)
                self.assertEqual(canonical_bytes(asdict(again.limit)),
                                 canonical_bytes(loads(receipts[-1]["response_body"])["preparation"]))
                self.assertEqual(self.receipts(), receipts)
                self.assertEqual(f.counts(), before)
                self.assertEqual(await self.checkpoint_rows(), checkpoints)
                self.assert_no_dispatch_or_terminal()
            finally:
                await self.close_graph()


if __name__ == "__main__":
    unittest.main()
