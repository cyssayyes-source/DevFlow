"""Actual nested checkpoint and active-driver proof before one model dispatch."""

from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import unittest

from devflow.agent.dispatch import graph_dispatch
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.model_call import compile_model_call_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.agent import ModelRoleRequest, PreparedModelStep
from devflow.runtime.ports.graph import GraphIdentity
from tests.agent.test_workflows import ModelRuntimeFixture, compile_workflow_root


class CheckedModelRuntime(ModelRuntimeFixture):
    def __init__(self, path):
        super().__init__(path)
        self.checks = 0
        self.before_check = None
        self.after_request_check = None
        self.checked = None

    async def request_model_once(self, identity, step):
        if self.before_check is not None:
            await self.before_check(identity, step)
        await self.driver.verify_prepared_step(identity, step)
        self.checked = step
        self.checks += 1
        return await super().request_model_once(identity, step)

    async def model_retry_ready(self, identity, step, outcome):
        if self.after_request_check is not None:
            await self.after_request_check(identity, step)
        return await super().model_retry_ready(identity, step, outcome)

    async def load_role_decision(self, identity, outcome):
        if self.after_request_check is not None:
            await self.after_request_check(identity, self.checked)
        return await super().load_role_decision(identity, outcome)


class PreparedModelGateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.identity = GraphIdentity("run-1", "thread-1", 1, "model-gate.v1", 1)
        self.runtime = CheckedModelRuntime(self.root / "ledger.sqlite3")
        self.addCleanup(self.runtime.close)
        self.step = PreparedModelStep("request-one", "model-one", "actor", "artifact-input", "a" * 64)

    def driver(self, saver):
        graph = compile_workflow_root(saver, compile_model_call_graph(self.runtime),
            ("identity", "model_request"), ("model_step", "model_outcome"))
        self.runtime.driver = DurableGraphAdapter(graph, saver, self.identity)
        return self.runtime.driver

    async def prepared(self, driver):
        position = await driver.start({"identity": asdict(self.identity),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            "model_request": asdict(ModelRoleRequest("request-one", "actor", "purpose-one"))})
        position = await driver.advance(position)
        self.assertEqual(position.tasks[-1].node, "request_once")
        return position

    async def finish(self, driver, position):
        for _ in range(12):
            if position.kind == "completion_candidate":
                return position
            position = await driver.advance(position)
        self.fail("Model workflow did not finish")

    async def test_actual_first_and_ready_retry_pass_active_checkpoint_gate(self):
        self.runtime.return_retry = self.runtime.allow_retry = True
        async with open_checkpoint_store(self.root / "checkpoint.sqlite3") as saver:
            driver = self.driver(saver)
            position = await self.prepared(driver)
            await self.finish(driver, position)
            self.assertEqual((self.runtime.checks, self.runtime.dispatches), (2, 2))
            self.assertEqual(self.runtime.checked, self.step)
            self.assertTrue((await driver.stop_and_drain(timeout=5)).writers_stopped)

    async def test_stopped_checkpoint_requires_new_active_driver_before_dispatch(self):
        path = self.root / "checkpoint.sqlite3"
        async with open_checkpoint_store(path) as saver:
            driver = self.driver(saver)
            position = await self.prepared(driver)
            with graph_dispatch(position), self.assertRaises(GraphConflict):
                await driver.verify_prepared_step(self.identity, self.step)
            await driver.stop_and_drain(timeout=5)
        async with open_checkpoint_store(path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await self.finish(driver, position)
            self.assertEqual(self.runtime.dispatches, 1)
            with self.assertRaises(GraphConflict):
                await driver.verify_prepared_step(self.identity, self.step)

    async def test_wrong_step_or_identity_is_rejected_inside_actual_request_node(self):
        async def check(identity, step):
            for other_identity, other_step in (
                (replace(identity, execution_epoch=2), step),
                (identity, replace(step, model_step_id="old-model")),
                (identity, replace(step, input_sha256="b" * 64)),
                (identity, replace(step, role="planner")),
            ):
                with self.assertRaises(GraphConflict):
                    await self.runtime.driver.verify_prepared_step(other_identity, other_step)
        self.runtime.before_check = check
        async with open_checkpoint_store(self.root / "checkpoint.sqlite3") as saver:
            driver = self.driver(saver)
            await self.finish(driver, await self.prepared(driver))
            self.assertEqual(self.runtime.dispatches, 1)

    async def test_retry_and_validation_nodes_cannot_reuse_historical_prepared_step(self):
        checks = []
        async def check(identity, step):
            with self.assertRaises(GraphConflict):
                await self.runtime.driver.verify_prepared_step(identity, step)
            checks.append(step)
        self.runtime.after_request_check = check
        self.runtime.return_retry = self.runtime.allow_retry = True
        async with open_checkpoint_store(self.root / "checkpoint.sqlite3") as saver:
            driver = self.driver(saver)
            await self.finish(driver, await self.prepared(driver))
            self.assertEqual(checks, [self.step, self.step])
            self.assertEqual(self.runtime.dispatches, 2)

    async def test_unconsumed_request_result_write_prevents_another_dispatch(self):
        async def write_result(identity, step):
            driver = self.runtime.driver
            snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
            child = snapshot.tasks[0].state
            await driver.saver.aput_writes(child.config, [("model_outcome", {
                "model_step_id": step.model_step_id, "kind": "unavailable",
            })], child.tasks[0].id)
        self.runtime.before_check = write_result
        async with open_checkpoint_store(self.root / "checkpoint.sqlite3") as saver:
            driver = self.driver(saver)
            position = await self.prepared(driver)
            with self.assertRaises(GraphConflict):
                await driver.advance(position)
            self.assertEqual(self.runtime.dispatches, 0)
            self.assertTrue((await driver.stop_and_drain(timeout=5)).driver_stopped)

    async def test_completion_proof_requires_stopped_root_and_exact_candidate(self):
        path = self.root / "checkpoint.sqlite3"
        async with open_checkpoint_store(path) as saver:
            driver = self.driver(saver)
            origin = await self.prepared(driver)
            completion = await self.finish(driver, origin)
            with self.assertRaises(GraphConflict):
                await driver.verify_completion_candidate(completion, "fixture")
            await driver.stop_and_drain(timeout=5)
            await driver.verify_completion_candidate(completion, "fixture")
            for position, reference in ((origin, "fixture"), (completion, "other"),
                    (replace(completion, checkpoint_id=origin.checkpoint_id), "fixture")):
                with self.assertRaises(GraphConflict):
                    await driver.verify_completion_candidate(position, reference)
        async with open_checkpoint_store(path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), completion)
            await driver.stop_and_drain(timeout=5)
            await driver.verify_completion_candidate(completion, "fixture")

    async def test_completion_proof_rejects_pending_gate_writes(self):
        async with open_checkpoint_store(self.root / "checkpoint.sqlite3") as saver:
            driver = self.driver(saver)
            completion = await self.finish(driver, await self.prepared(driver))
            await driver.stop_and_drain(timeout=5)
            snapshot = await driver.graph.aget_state(driver.config)
            await saver.aput_writes(snapshot.config, [("completion", "unconsumed-candidate")], snapshot.tasks[0].id)
            with self.assertRaises(GraphConflict):
                await driver.verify_completion_candidate(completion, "fixture")

    async def test_stop_during_final_checkpoint_read_blocks_model_dispatch(self):
        async def stop_before_return(identity, step):
            driver = self.runtime.driver
            original = driver._snapshot
            reads = 0
            async def snapshot():
                nonlocal reads
                value = await original()
                reads += 1
                if reads == 2:
                    await driver.stop_and_drain(timeout=0)
                return value
            driver._snapshot = snapshot
            self.addCleanup(setattr, driver, "_snapshot", original)
        self.runtime.before_check = stop_before_return
        async with open_checkpoint_store(self.root / "checkpoint.sqlite3") as saver:
            driver = self.driver(saver)
            position = await self.prepared(driver)
            with self.assertRaises(GraphConflict):
                await driver.advance(position)
            self.assertEqual(self.runtime.dispatches, 0)
            self.assertTrue((await driver.stop_and_drain(timeout=5)).writers_stopped)


if __name__ == "__main__":
    unittest.main()
