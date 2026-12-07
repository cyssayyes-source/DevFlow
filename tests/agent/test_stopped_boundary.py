"""Stopped-boundary facts use the original real saver and nested graph tasks."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import unittest

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.model_call import compile_model_call_graph
from devflow.agent.run_graph import compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.agent import ModelOutcome, ModelRoleRequest
from devflow.runtime.ports.graph import GraphIdentity, WaitBinding
from tests.agent.test_run_graph import AgentRuntimeFixture
from tests.agent.test_workflows import ModelRuntimeFixture, compile_workflow_root


class StoppedBoundaryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.identity = GraphIdentity("run-1", "thread-1", 1, "stopped-boundary.v1", 1)

    def runtime(self, kind=AgentRuntimeFixture):
        runtime = kind(self.root / "ledger.sqlite3")
        self.addCleanup(runtime.close)
        return runtime

    def initial(self):
        return {"identity": asdict(self.identity), "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
                "trigger_ref": "goal", "model_request": asdict(ModelRoleRequest("request-one", "actor", "purpose-one"))}

    async def test_control_reason_requires_exact_current_control_lineage(self):
        runtime = self.runtime()
        async def paused(*args):
            return "paused"
        runtime.require_confirmed_inputs = paused
        async with open_checkpoint_store(self.root / "checkpoints.db") as saver:
            graph = compile_run_graph(runtime, saver, max_tool_calls=4)
            driver = DurableGraphAdapter(graph, saver, self.identity)
            origin = await driver.start(self.initial())
            position = await driver.advance(origin)
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
            await driver.stop_and_drain(timeout=2)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.control_status, "verified")
            self.assertEqual(facts.control_reason, "paused")
            self.assertEqual(facts.control_task.node, "control_boundary")
            self.assertNotEqual(facts.control_task.checkpoint_id, position.checkpoint_id)
            self.assertIsNone(facts.completion_candidate_ref)
            self.assertIsNone(facts.model_retry)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(origin)
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(replace(position, identity=replace(self.identity, execution_epoch=2)))
        async with open_checkpoint_store(self.root / "checkpoints.db") as saver:
            driver = DurableGraphAdapter(compile_run_graph(runtime, saver, max_tool_calls=4), saver, self.identity)
            self.assertEqual(await driver.inspect(), position)
            await driver.stop_and_drain(timeout=2)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)

    async def test_initial_stale_reason_is_never_current_control(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "checkpoints.db") as saver:
            driver = DurableGraphAdapter(compile_run_graph(runtime, saver, max_tool_calls=4), saver, self.identity)
            position = await driver.start({**self.initial(), "control_reason": "stale_failure"})
            await driver.stop_and_drain(timeout=2)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.control_status, "not_control")
            self.assertIsNone(facts.control_reason)

    async def test_retry_reads_original_child_step_without_running_readiness_or_request(self):
        runtime = self.runtime(ModelRuntimeFixture)
        runtime.return_retry = True
        async with open_checkpoint_store(self.root / "checkpoints.db") as saver:
            graph = compile_workflow_root(saver, compile_model_call_graph(runtime),
                ("identity", "model_request"), ("model_step", "model_outcome"))
            driver = DurableGraphAdapter(graph, saver, self.identity)
            position = await driver.start(self.initial())
            position = await driver.advance(position)
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "retry_gate")
            await driver.stop_and_drain(timeout=2)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.model_retry.task, position.tasks[-1])
            self.assertTrue(facts.model_retry.task.checkpoint_namespace)
            self.assertEqual(facts.model_retry.step.model_step_id, "model-one")
            self.assertEqual(facts.model_retry.outcome.retry_ref, "retry-one")
            self.assertEqual(runtime.dispatches, 1)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)

    async def test_completion_reads_exact_candidate_and_rejects_pending_writes(self):
        runtime = self.runtime(ModelRuntimeFixture)
        async with open_checkpoint_store(self.root / "checkpoints.db") as saver:
            graph = compile_workflow_root(saver, compile_model_call_graph(runtime),
                ("identity", "model_request"), ("model_step", "model_outcome"))
            driver = DurableGraphAdapter(graph, saver, self.identity)
            position = await driver.start(self.initial())
            for _ in range(10):
                if position.kind == "completion_candidate":
                    break
                position = await driver.advance(position)
            await driver.stop_and_drain(timeout=2)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.completion_candidate_ref, "fixture")
            await driver.verify_completion_candidate(position, facts.completion_candidate_ref)
            snapshot = await graph.aget_state(driver.config)
            await saver.aput_writes(snapshot.config, [("completion", "pending")], snapshot.tasks[0].id)
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)

    async def test_human_control_does_not_reuse_old_root_reason(self):
        runtime = self.runtime()
        runtime.actor_decision = "question"
        runtime.withdrawn = True
        runtime.route = "paused"
        runtime.binding = WaitBinding("question", "wait-one", 1)
        async with open_checkpoint_store(self.root / "checkpoints.db") as saver:
            driver = DurableGraphAdapter(compile_run_graph(runtime, saver, max_tool_calls=4), saver, self.identity)
            position = await driver.start(self.initial())
            for _ in range(40):
                snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
                if snapshot.values.get("wait_route") == "paused" and position.next_nodes == ("input_sync",):
                    break
                position = await driver.advance(position)
            else:
                self.fail("Real nested human graph did not reach paused root boundary")
            self.assertEqual(snapshot.values["control_reason"], "ready")
            await driver.stop_and_drain(timeout=2)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.control_status, "verified")
            self.assertEqual(facts.control_reason, "paused")
            self.assertEqual(facts.control_task.node, "control_boundary")

    async def test_missing_control_source_receipt_is_explicitly_unverified(self):
        runtime = self.runtime()
        async def paused(*args):
            return "paused"
        runtime.require_confirmed_inputs = paused
        async with open_checkpoint_store(self.root / "checkpoints.db") as saver:
            driver = DurableGraphAdapter(compile_run_graph(runtime, saver, max_tool_calls=4), saver, self.identity)
            position = await driver.advance(await driver.start(self.initial()))
            await driver.stop_and_drain(timeout=2)
            root = await saver.aget_tuple(driver.config)
            parent = await saver.aget_tuple(root.parent_config)
            grandparent = await saver.aget_tuple(parent.parent_config)
            await saver.conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_id=? AND channel='control_reason'",
                (self.identity.graph_thread_id, grandparent.config["configurable"]["checkpoint_id"]))
            await saver.conn.commit()
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.control_status, "unverified")
            self.assertIsNone(facts.control_reason)

    async def test_retry_rejects_changed_child_identity_step_outcome_and_pending_writes(self):
        runtime = self.runtime(ModelRuntimeFixture)
        runtime.return_retry = True
        async with open_checkpoint_store(self.root / "checkpoints.db") as saver:
            graph = compile_workflow_root(saver, compile_model_call_graph(runtime),
                ("identity", "model_request"), ("model_step", "model_outcome"))
            driver = DurableGraphAdapter(graph, saver, self.identity)
            position = await driver.start(self.initial())
            position = await driver.advance(await driver.advance(position))
            await driver.stop_and_drain(timeout=2)
            snapshot = await graph.aget_state(driver.config, subgraphs=True)
            child = snapshot.tasks[0].state
            original = await saver.aget_tuple(child.config)
            mutations = (
                lambda values: values["identity"].update(execution_epoch=2),
                lambda values: values["model_step"].update(role="planner"),
                lambda values: values["model_outcome"].update(model_step_id="other-step"),
                lambda values: values["model_outcome"].update(retry_ref=None),
            )
            for mutate in mutations:
                checkpoint = deepcopy(original.checkpoint)
                mutate(checkpoint["channel_values"])
                await saver.aput(original.parent_config or original.config, checkpoint, original.metadata, {})
                with self.assertRaises(GraphConflict):
                    await driver.inspect_stopped_boundary(position)
                await saver.aput(original.parent_config or original.config, original.checkpoint, original.metadata, {})
            await saver.aput_writes(child.config, [("__error__", "failed")], child.tasks[0].id)
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
            self.assertEqual(runtime.dispatches, 1)

    async def test_cancelled_inspection_retains_original_reader_until_drained(self):
        runtime = self.runtime()
        entered, release = asyncio.Event(), asyncio.Event()
        async with open_checkpoint_store(self.root / "checkpoints.db") as saver:
            graph = compile_run_graph(runtime, saver, max_tool_calls=4)
            driver = DurableGraphAdapter(graph, saver, self.identity)
            position = await driver.start(self.initial())
            await driver.stop_and_drain(timeout=2)
            original = saver.aget_tuple
            async def delayed(config):
                entered.set()
                await release.wait()
                return await original(config)
            saver.aget_tuple = delayed
            caller = asyncio.create_task(driver.inspect_stopped_boundary(position))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                self.assertTrue(saver.driver_active(self.identity.graph_thread_id))
                other = DurableGraphAdapter(graph, saver, self.identity)
                with self.assertRaises(RuntimeError):
                    await other.inspect()
                self.assertFalse((await driver.stop_and_drain(timeout=0)).driver_stopped)
            finally:
                release.set()
                self.assertTrue((await driver.stop_and_drain(timeout=2)).writers_stopped)
                saver.aget_tuple = original
            self.assertEqual((await driver.inspect_stopped_boundary(position)).position, position)

    async def test_completed_model_child_can_finish_original_parent_wrapper(self):
        runtime = self.runtime()
        requests = []
        async def unavailable(identity, step):
            requests.append(step)
            return ModelOutcome(step.model_step_id, "unavailable", "attempt-one", error_code="MODEL_RESPONSE_INVALID")
        runtime.request_model_once = unavailable
        async with open_checkpoint_store(self.root / "checkpoints.db") as saver:
            graph = compile_run_graph(runtime, saver, max_tool_calls=4)
            driver = DurableGraphAdapter(graph, saver, self.identity)
            position = await driver.start(self.initial())
            for _ in range(12):
                snapshot = await graph.aget_state(driver.config, subgraphs=True)
                child = snapshot.tasks[0].state
                if snapshot.next == ("model",) and child is not None and not child.next:
                    break
                position = await driver.advance(position)
            else:
                self.fail("Completed model child boundary was not reached")
            await driver.stop_and_drain(timeout=2)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.position, position)
            self.assertEqual(facts.control_status, "not_control")
            self.assertIsNone(facts.model_retry)
            self.assertIsNone(facts.completion_candidate_ref)
            await saver.aput_writes(child.config, [("model_outcome", "pending")], "uncertain-child-task")
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
            await saver.conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=? AND task_id=?",
                (self.identity.graph_thread_id, child.config["configurable"]["checkpoint_ns"],
                 child.config["configurable"]["checkpoint_id"], "uncertain-child-task"))
            await saver.conn.commit()
            driver = DurableGraphAdapter(graph, saver, self.identity)
            for _ in range(4):
                position = await driver.advance(position)
                if position.next_nodes == ("input_sync",):
                    break
            await driver.stop_and_drain(timeout=2)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual((facts.control_status, facts.control_reason), ("verified", "MODEL_RESPONSE_INVALID"))
            self.assertEqual(len(requests), 1)


if __name__ == "__main__":
    unittest.main()
