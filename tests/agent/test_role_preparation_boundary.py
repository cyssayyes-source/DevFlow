"""Real saver candidate stops; fixture receipts are not A's compaction ledger."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import unittest

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.logical_run import compile_logical_run_graph
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.agent.role_preparation import compile_role_preparation_run_graph, StoppedRolePreparationReader
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.graph import GraphIdentity, ResumeIntent
from devflow.runtime.ports.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.runtime.ports.role_preparation import (
    ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_PROTOCOL, ROLE_PREPARATION_STATE_VERSION,
)
from tests.agent import test_logical_run as support


class RolePreparationBoundaryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.fixture = support.LogicalRunTests()
        self.fixture.addCleanup = self.addCleanup
        self.fixture.setUp()
        self.fixture.identity = GraphIdentity("run-1", "thread-1", 1,
            ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION)
        self.fixture.driver = self.driver

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def driver(self, saver):
        fixture = self.fixture
        driver = DurableGraphAdapter(compile_role_preparation_run_graph(fixture.runtime, saver,
            logical_runtime=fixture.runtime, retry_resolver=fixture.runtime, max_tool_calls=4),
            saver, fixture.identity)
        fixture.runtime.driver = driver
        return driver

    async def prepared(self, saver):
        f = self.fixture
        origin = await f.until(saver, await f.start(saver), lambda value: value.next_nodes == ("prepare_role",))
        position = await f.advance(saver, origin)
        self.assertEqual(position.next_nodes, ("model",))
        self.assertEqual(len(position.tasks), 1)
        return origin, position

    async def test_original_request_is_stopped_before_count_and_reopens_without_writes(self):
        f = self.fixture
        async with open_checkpoint_store(f.path) as saver:
            origin, position = await self.prepared(saver)
            reader = StoppedRolePreparationReader(f.runtime.driver)
            before = await f.rows(saver)
            proof = await reader.inspect_role_preparation(position)
            self.assertEqual((proof.origin, proof.position), (origin, position))
            self.assertEqual((proof.request.role, proof.request.purpose_ref, proof.trigger_ref),
                             ("planner", "initial-snapshot", "initial-snapshot"))
            self.assertEqual((proof.applied_input_seq, proof.context_revision, proof.step_id), (0, 0, None))
            self.assertEqual((f.runtime.preparations, f.runtime.attempts, f.runtime.model_requests), ([], [], []))
            receipts = tuple(f.runtime.db.execute("SELECT * FROM receipts ORDER BY key"))
            self.assertEqual(len(receipts), 1)
            self.assertTrue(receipts[0][0].startswith("role:"))
            self.assertEqual(await f.rows(saver), before)
            facts = await f.runtime.driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.control_status, "not_control")
        async with open_checkpoint_store(f.path) as saver:
            driver = self.driver(saver)
            reader = StoppedRolePreparationReader(driver)
            with self.assertRaises(GraphConflict):
                await reader.inspect_role_preparation(position)
            self.assertEqual(await driver.inspect(), position)
            await f.stop(driver)
            self.assertEqual(await reader.inspect_role_preparation(position), proof)
            self.assertEqual(await f.rows(saver), before)
            self.assertEqual(tuple(f.runtime.db.execute("SELECT * FROM receipts ORDER BY key")), receipts)
            current = await f.advance(saver, position)
            self.assertEqual(current.tasks[-1].node, "request_once")
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (1, 0))
            for wrong in (current, position):
                with self.assertRaises(GraphConflict):
                    await StoppedRolePreparationReader(f.runtime.driver).inspect_role_preparation(wrong)

    async def test_new_compiler_identity_and_markers_are_not_interchangeable(self):
        f = self.fixture
        async with open_checkpoint_store(f.path) as saver:
            new = compile_role_preparation_run_graph(f.runtime, saver,
                logical_runtime=f.runtime, retry_resolver=f.runtime, max_tool_calls=4)
            old = compile_logical_run_graph(f.runtime, saver,
                logical_runtime=f.runtime, retry_resolver=f.runtime, max_tool_calls=4)
            original = replace(f.identity, graph_version=LOGICAL_RUN_GRAPH_VERSION,
                               state_schema_version=LOGICAL_RUN_STATE_VERSION)
            for graph, identity in ((new, original), (old, f.identity),
                    (new, replace(f.identity, state_schema_version=7)),
                    (old, replace(original, state_schema_version=8))):
                with self.assertRaises(GraphConflict):
                    DurableGraphAdapter(graph, saver, identity)
            _, position = await self.prepared(saver)
            driver = f.runtime.driver
            root = await saver.aget_tuple(driver.config)
            changed = deepcopy(root.checkpoint)
            changed["channel_values"]["role_preparation_protocol"] = "foreign"
            await saver.aput(root.parent_config, changed, root.metadata, {})
            with self.assertRaises(GraphConflict):
                await driver.inspect()
            await saver.aput(root.parent_config, root.checkpoint, root.metadata, {})
            self.assertEqual(await driver.inspect(), position)

    async def test_changed_request_cursor_parent_and_channel_history_are_rejected(self):
        f = self.fixture
        async with open_checkpoint_store(f.path) as saver:
            _, position = await self.prepared(saver)
            driver = f.runtime.driver
            reader = StoppedRolePreparationReader(driver)
            proof = await reader.inspect_role_preparation(position)
            root = await saver.aget_tuple(driver.config)
            parent = await saver.aget_tuple(root.parent_config)
            cases = [
                (root, {"model_request": {**asdict(proof.request), "request_id": "another"}}),
                (root, {"model_request": {**asdict(proof.request), "purpose_ref": "another"}}),
                (root, {"model_request": {**asdict(proof.request), "role": "compactor"}}),
                (root, {"input_cursor": {"applied_input_seq": 1, "context_revision": 0}}),
                (root, {"input_cursor": {"applied_input_seq": False, "context_revision": 0}}),
                (root, {"step_id": "another"}),
                (root, {"trigger_ref": "another"}),
                (root, {"logical_model_preparation": {"decision_ref": "forged"}}),
                (root, {"completion": "old-report"}),
                (root, {"model_retry_ready": True}),
                (parent, {"trigger_ref": "another"}),
                (parent, {"role": "actor"}),
                (parent, {"step_id": "another"}),
            ]
            for record, changes in cases:
                with self.subTest(changes=changes):
                    changed = deepcopy(record.checkpoint)
                    changed["channel_values"].update(changes)
                    await saver.aput(record.parent_config, changed, record.metadata, {})
                    try:
                        with self.assertRaises(GraphConflict):
                            await reader.inspect_role_preparation(position)
                    finally:
                        await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            for name in ("versions_seen", "channel_versions"):
                changed = deepcopy(root.checkpoint)
                changed[name] = {}
                await saver.aput(root.parent_config, changed, root.metadata, {})
                try:
                    with self.assertRaises(GraphConflict):
                        await reader.inspect_role_preparation(position)
                finally:
                    await saver.aput(root.parent_config, root.checkpoint, root.metadata, {})
            self.assertEqual(await reader.inspect_role_preparation(position), proof)
            await saver.aput_writes(parent.config, [("__error__", "unresolved")], proof.origin.tasks[0].task_id)
            with self.assertRaises(GraphConflict):
                await reader.inspect_role_preparation(position)

    async def test_original_child_orphan_write_blocks_preparation_proof(self):
        f = self.fixture
        async with open_checkpoint_store(f.path) as saver:
            _, position = await self.prepared(saver)
            driver = f.runtime.driver
            reader = StoppedRolePreparationReader(driver)
            await saver.aput_writes({"configurable": {"thread_id": f.identity.graph_thread_id,
                "checkpoint_ns": "model:other-task", "checkpoint_id": "orphan"}}, [("value", "other")], "other")
            await reader.inspect_role_preparation(position)
            await saver.aput_writes({"configurable": {"thread_id": f.identity.graph_thread_id,
                "checkpoint_ns": "model:" + position.tasks[0].task_id,
                "checkpoint_id": "orphan"}}, [("value", "unresolved")], "original")
            with self.assertRaises(GraphConflict):
                await reader.inspect_role_preparation(position)

    async def test_root_pending_writes_and_wrong_position_are_rejected(self):
        f = self.fixture
        async with open_checkpoint_store(f.path) as saver:
            origin, position = await self.prepared(saver)
            reader = StoppedRolePreparationReader(f.runtime.driver)
            for changed in (origin, replace(position, checkpoint_id="foreign"),
                            replace(position, identity=replace(f.identity, execution_epoch=2)),
                            replace(position, tasks=(replace(position.tasks[0], task_id="foreign"),))):
                with self.assertRaises(GraphConflict):
                    await reader.inspect_role_preparation(changed)
            root = await saver.aget_tuple(f.runtime.driver.config)
            await saver.aput_writes(root.config, [("__resume__", "unresolved")], position.tasks[0].task_id)
            with self.assertRaises(GraphConflict):
                await reader.inspect_role_preparation(position)

    async def test_cancelled_reader_retains_original_ownership_until_actual_read_returns(self):
        f = self.fixture
        async with open_checkpoint_store(f.path) as saver:
            _, position = await self.prepared(saver)
            driver = f.runtime.driver
            original = saver.aget_tuple
            entered, release = asyncio.Event(), asyncio.Event()

            async def delayed(config):
                entered.set()
                await release.wait()
                return await original(config)

            saver.aget_tuple = delayed
            task = asyncio.create_task(StoppedRolePreparationReader(driver).inspect_role_preparation(position))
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
            self.assertEqual((await StoppedRolePreparationReader(driver).inspect_role_preparation(position)).position, position)

    async def test_original_request_and_retry_checks_remain_active(self):
        f = self.fixture
        f.runtime.maximum = 1
        f.runtime.retry = f.runtime.checkpoints = True
        async with open_checkpoint_store(f.path) as saver:
            _, position = await self.prepared(saver)
            position = await f.until(saver, position, lambda value: value.tasks[-1].node == "retry_gate")
            f.runtime.retry_disposition = "ready"
            position = await f.until(saver, await f.advance(saver, position),
                                     lambda value: value.tasks[-1].node == "retry_gate")
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (1, 2))
            f.runtime.retry_disposition = "superseded"
            position = await f.until(saver, position, lambda value: value.next_nodes == ("input_sync",))
            self.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts)), (1, 2))
            self.assertEqual(f.runtime.model_requests, [])

    async def test_retained_approval_history_and_next_role_stop_use_original_graph(self):
        f = self.fixture
        f.runtime = support.ApprovalLogicalRuntime(f.root / "approval.sqlite3")
        self.addCleanup(f.runtime.close)
        f.runtime.maximum = 2
        async with open_checkpoint_store(f.path) as saver:
            position = await f.until(saver, await f.start(saver), lambda value: bool(value.waits))
            for index, call in enumerate(f.runtime.calls):
                position = await f.until(saver, position, lambda value: bool(value.waits))
                target = position.waits[0]
                driver = self.driver(saver)
                try:
                    position = await driver.resume(position, ResumeIntent("intent:" + call, target, "decision", "decision:" + call))
                finally:
                    await f.stop(driver)
                evidence = await driver.inspect_wait(target.binding)
                f.runtime.confirm(evidence)
                f.runtime.authorize_fixture_call(call, evidence)
                f.runtime.route = "paused"
                position = await f.advance(saver, position)
                self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
                await f.runtime.driver.inspect_stopped_boundary(position)
                self.assertEqual(f.runtime.executed, list(f.runtime.calls[:index]))
                f.runtime.route = "proceed"
                position = await f.until(saver, position, lambda _: len(f.runtime.executed) == index + 1)
            position = await f.until(saver, position,
                lambda value: value.next_nodes == ("model",) and len(value.tasks) == 1)
            proof = await StoppedRolePreparationReader(f.runtime.driver).inspect_role_preparation(position)
            self.assertEqual(proof.request.role, "actor")
            self.assertEqual(proof.step_id, "step-one")
            self.assertEqual(len(f.runtime.preparations), 2)
            position = await f.until(saver, position, lambda value: value.next_nodes == ("loop_limit_gate",))
            await StoppedModelLoopReader(f.runtime.driver).inspect_model_loop_limit(position)

    async def test_all_role_requests_stop_before_count_and_final_report_completes(self):
        f = self.fixture
        roles = []
        async with open_checkpoint_store(f.path) as saver:
            position = await f.start(saver)
            for _ in range(80):
                if position.kind == "completion_candidate":
                    break
                if position.next_nodes == ("model",) and len(position.tasks) == 1:
                    proof = await StoppedRolePreparationReader(f.runtime.driver).inspect_role_preparation(position)
                    self.assertEqual(len(f.runtime.preparations), len(roles))
                    roles.append(proof.request.role)
                position = await f.advance(saver, position)
            self.assertEqual(position.kind, "completion_candidate")
            self.assertEqual(roles, ["planner", "actor", "actor", "evaluator", "reporter"])
            self.assertEqual(f.runtime.model_requests, roles)
            self.assertEqual([item.ordinal for item in f.runtime.preparations], [1, 2, 3, 4, 5])
            self.assertEqual(f.runtime.staged, 1)
            before = await f.rows(saver)
            await f.runtime.driver.verify_completion_candidate(position, "completion-one")
            self.assertEqual(await f.rows(saver), before)


if __name__ == "__main__":
    unittest.main()
