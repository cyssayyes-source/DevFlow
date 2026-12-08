"""Real checkpoint lineage with deterministic receipts, not runtime adoption."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import json
import unittest

from devflow.agent.compaction_run import compile_compaction_run_graph
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.logical_model import preparation
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.agent.successor_run import compile_compaction_successor_run_graph, document
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.agent import ModelGraphError, PreparedModelStep
from devflow.runtime.ports.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.runtime.ports.compaction_link import PreparedCompactionLink, SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION
from devflow.runtime.ports.graph import GraphIdentity
from devflow.runtime.ports.logical_model import ModelLoopLimit, PreparedLogicalModel
from tests.agent import test_compaction_run as support
from tests.agent.test_compaction_link_documents import link_fixture


class SuccessorFixture(support.CompactionFixture):
    def __init__(self, path):
        super().__init__(path)
        self.successor = None
        self.missing = False
        self.bad_input = False
        self.proofs = []

    async def load_compaction_successor(self, identity, request):
        self.proofs.append(await self.driver.verify_successor_route(identity, request))
        if self.missing:
            raise ModelGraphError("Missing original successor registration")
        base = link_fixture().successor
        self.successor = replace(base, compaction=request,
            request=replace(base.request, role=request.original_request.role, purpose_ref=request.original_request.purpose_ref))
        return self.successor

    async def prepare_successor_step(self, identity, successor):
        self.proofs.append(await self.driver.verify_successor_preparation(identity, successor))
        key = "logical:" + successor.request.request_id
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        if row:
            return preparation(json.loads(row[0]))
        count = self.db.execute("SELECT count(*) FROM receipts WHERE key LIKE 'logical:%'").fetchone()[0]
        if count >= self.maximum:
            result = ModelLoopLimit(identity, successor.request, "limit_successor", "c" * 64, self.maximum, self.maximum)
        else:
            step = PreparedModelStep(successor.request.request_id, "successor_step", successor.request.role,
                "foreign" if self.bad_input else successor.input_ref.artifact_id, successor.input_ref.sha256)
            result = PreparedLogicalModel(identity, successor.request, step, "prepared_successor", "c" * 64,
                                          count + 1, self.maximum)
        self.put(key, asdict(result))
        self.preparations.append(result)
        return result


class SuccessorRunTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = support.CompactionRunTests()
        self.base.addCleanup = self.addCleanup
        self.base.setUp()
        self.f = self.base.f
        self.f.runtime = SuccessorFixture(self.f.root / "successor.sqlite3")
        self.addCleanup(self.f.runtime.close)
        self.f.identity = GraphIdentity("run-1", "thread-1", 1, SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION)
        self.f.driver = self.driver

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def graph(self, saver):
        r = self.f.runtime
        return compile_compaction_successor_run_graph(r, saver, logical_runtime=r,
            retry_resolver=r, compaction_runtime=r, successor_runtime=r, max_tool_calls=4)

    def driver(self, saver):
        driver = DurableGraphAdapter(self.graph(saver), saver, self.f.identity)
        self.f.runtime.driver = driver
        return driver

    async def gate(self, saver):
        position = await self.base.result(saver)
        self.assertEqual(position.next_nodes, ("compaction_ready",))
        return await self.f.until(saver, position, lambda item: item.tasks[-1].node == "successor_adoption_gate")

    async def test_original_link_reopens_without_mutation_and_gate_cannot_send(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.gate(saver)
            proof = await f.runtime.driver.inspect_compaction_link(position)
            self.assertEqual(proof.link.successor, f.runtime.successor)
            self.assertEqual(proof.link.preparation.ordinal, 2)
            self.assertEqual(proof.origin.tasks[-1].node, "prepare_successor_step")
            self.assertEqual(proof.origin, f.runtime.proofs[-1])
            self.assertEqual(len(f.runtime.attempts), 1)
            self.assertEqual(f.runtime.model_requests, [])
            root = await f.runtime.driver.graph.aget_state(f.runtime.driver.config)
            self.assertEqual(root.values["model_request"], asdict(f.runtime.binding.original_request))
            self.assertIsNone(root.values["compaction_link"])
            rows = await f.rows(saver)
            receipts = tuple(f.runtime.db.execute("SELECT * FROM receipts ORDER BY key"))
        async with open_checkpoint_store(f.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await f.stop(driver)
            for _ in range(2):
                self.assertEqual(await driver.inspect_compaction_link(position), proof)
            self.assertEqual(await f.rows(saver), rows)
            self.assertEqual(tuple(f.runtime.db.execute("SELECT * FROM receipts ORDER BY key")), receipts)
            with self.assertRaisesRegex(ModelGraphError, "adoption is not implemented"):
                await f.advance(saver, position)
            self.assertEqual((len(f.runtime.attempts), len(f.runtime.preparations)), (1, 2))

    async def test_last_slot_limit_has_no_link_or_successor_send(self):
        f = self.f
        f.runtime.maximum = 1
        async with open_checkpoint_store(f.path) as saver:
            position = await self.base.result(saver)
            position = await f.until(saver, position, lambda item: item.next_nodes == ("successor_limit",))
            values = (await f.runtime.driver.graph.aget_state(f.runtime.driver.config)).values
            self.assertIsNone(values["compaction_link"])
            limit = preparation(values["successor_preparation"])
            self.assertIsInstance(limit, ModelLoopLimit)
            self.assertEqual(limit.request, f.runtime.successor.request)
            proof = await StoppedModelLoopReader(f.runtime.driver).inspect_model_loop_limit(position)
            self.assertEqual(proof.limit, limit)
            with self.assertRaises(GraphConflict):
                await f.runtime.driver.inspect_compaction_link(position)
            count = len(f.runtime.preparations)
            for _ in range(2):
                position = await f.advance(saver, position)
                self.assertEqual((await StoppedModelLoopReader(f.runtime.driver).inspect_model_loop_limit(position)).limit, limit)
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (count, 1))

    async def test_explicit_identity_and_missing_registration_refuse(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            old = replace(f.identity, graph_version=COMPACTION_GRAPH_VERSION, state_schema_version=COMPACTION_STATE_VERSION)
            old_graph = compile_compaction_run_graph(f.runtime, saver, logical_runtime=f.runtime,
                retry_resolver=f.runtime, compaction_runtime=f.runtime, max_tool_calls=4)
            for graph, identity in ((self.graph(saver), old), (old_graph, f.identity),
                                    (self.graph(saver), replace(f.identity, state_schema_version=9))):
                with self.assertRaises(GraphConflict):
                    DurableGraphAdapter(graph, saver, identity)
            position = await self.base.result(saver)
            f.runtime.missing = True
            with self.assertRaisesRegex(ModelGraphError, "Missing original"):
                await f.advance(saver, position)
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (1, 1))

    async def test_live_route_and_preparation_reject_changed_complete_values(self):
        f = self.f
        load, prepare = f.runtime.load_compaction_successor, f.runtime.prepare_successor_step
        async def checked_load(identity, request):
            with self.assertRaises(GraphConflict):
                await f.runtime.driver.verify_successor_route(identity, replace(request, decision_ref="foreign"))
            return await load(identity, request)
        async def checked_prepare(identity, binding):
            for changed in (replace(binding, ready_ref="foreign"),
                            replace(binding, input_ref=replace(binding.input_ref, size_bytes=101))):
                with self.assertRaises(GraphConflict):
                    await f.runtime.driver.verify_successor_preparation(identity, changed)
            return await prepare(identity, binding)
        f.runtime.load_compaction_successor, f.runtime.prepare_successor_step = checked_load, checked_prepare
        async with open_checkpoint_store(f.path) as saver:
            position = await self.gate(saver)
            proof = await f.runtime.driver.inspect_compaction_link(position)
            for action in (f.runtime.driver.verify_successor_route(f.identity, proof.link.successor.compaction),
                           f.runtime.driver.verify_successor_preparation(f.identity, proof.link.successor),
                           f.runtime.driver.verify_successor_step(f.identity, proof.link)):
                with self.assertRaises(GraphConflict):
                    await action

    async def test_changed_prepared_input_never_creates_link(self):
        f = self.f
        f.runtime.bad_input = True
        async with open_checkpoint_store(f.path) as saver:
            position = await self.base.result(saver)
            position = await f.until(saver, position, lambda item: item.tasks[-1].node == "prepare_successor_step")
            with self.assertRaises(ValueError):
                await f.advance(saver, position)
            snapshot = await f.runtime.driver.graph.aget_state(f.runtime.driver.config, subgraphs=True)
            self.assertNotIn("compaction_link", snapshot.tasks[0].state.values)
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (2, 1))

    async def test_stop_during_active_preparation_proof_prevents_count(self):
        f = self.f
        original_prepare = f.runtime.prepare_successor_step
        async def prepare(identity, binding):
            driver = f.runtime.driver
            original_expected = driver._expected
            async def stopped(expected):
                snapshot = await original_expected(expected)
                driver._stopped = True
                return snapshot
            driver._expected = stopped
            try:
                return await original_prepare(identity, binding)
            finally:
                driver._expected = original_expected
        f.runtime.prepare_successor_step = prepare
        async with open_checkpoint_store(f.path) as saver:
            position = await self.base.result(saver)
            position = await f.until(saver, position, lambda item: item.tasks[-1].node == "prepare_successor_step")
            with self.assertRaisesRegex(GraphConflict, "stopped during"):
                await f.advance(saver, position)
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (1, 1))

    async def test_changed_link_parent_or_pending_write_refuses(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.gate(saver)
            driver = f.runtime.driver
            proof = await driver.inspect_compaction_link(position)
            snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
            child = await saver.aget_tuple(snapshot.tasks[0].state.config)
            root = await saver.aget_tuple(snapshot.config)
            route = await saver.aget_tuple(root.parent_config)
            for record, field, value in (
                    (child, "compaction_link", document(replace(proof.link,
                        successor=replace(proof.link.successor, ready_ref="foreign")))),
                    (root, "compaction_outcome", {**snapshot.values["compaction_outcome"], "response_ref": "foreign"}),
                    (route, "model_request", asdict(proof.link.successor.request))):
                changed = deepcopy(record.checkpoint)
                changed["channel_values"][field] = value
                await saver.aput(record.parent_config, changed, record.metadata, {})
                try:
                    with self.assertRaises(GraphConflict):
                        await driver.inspect_compaction_link(position)
                finally:
                    await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            self.assertEqual(await driver.inspect_compaction_link(position), proof)
            wrong_metadata = {**child.metadata, "parents": {"": "foreign-checkpoint"}}
            await saver.aput(child.parent_config, child.checkpoint, wrong_metadata, {})
            try:
                with self.assertRaises(GraphConflict):
                    await driver.inspect_compaction_link(position)
            finally:
                await saver.aput(child.parent_config, child.checkpoint, child.metadata, {})
            await saver.aput_writes(child.config, [("__resume__", "foreign")], position.tasks[-1].task_id)
            with self.assertRaises(GraphConflict):
                await driver.inspect_compaction_link(position)

    async def test_cancelled_link_read_retains_original_owner_until_drained(self):
        f = self.f
        async with open_checkpoint_store(f.path) as saver:
            position = await self.gate(saver)
            driver, original = f.runtime.driver, saver.aget_tuple
            entered, release = asyncio.Event(), asyncio.Event()
            async def blocked(config):
                entered.set()
                await release.wait()
                return await original(config)
            saver.aget_tuple = blocked
            task = asyncio.create_task(driver.inspect_compaction_link(position))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertFalse((await driver.stop_and_drain(timeout=0)).driver_stopped)
                self.assertTrue(saver.driver_active(f.identity.graph_thread_id))
            finally:
                release.set()
                await f.stop(driver)
                saver.aget_tuple = original
            await driver.inspect_compaction_link(position)


if __name__ == "__main__":
    unittest.main()
