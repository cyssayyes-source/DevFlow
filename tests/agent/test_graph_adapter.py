from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, TypedDict
from unittest.mock import patch

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.runs.graph import GraphIdentity, InputBatch, ResumeIntent, WaitBinding


class FixtureState(TypedDict, total=False):
    identity: dict[str, Any]
    input_cursor: dict[str, int]
    input_batch: dict[str, Any]
    boundary_kind: str
    continuation_id: str
    completion: str | None
    wait_consumption: dict[str, Any]
    wait_binding: dict[str, Any]
    operation_count: int


def compile_fixture(saver, visits, *, block_operation=None):
    """Real nested SDK graph with fixture runtime facts, never a product agent."""
    child = StateGraph(FixtureState)

    def prepare(value):
        visits.append("prepare")
        return {"wait_binding": value["wait_binding"]}

    def human(value):
        intent = interrupt(value["wait_binding"])
        return {"wait_consumption": {"binding": value["wait_binding"], "intent_id": intent["intent_id"]}}

    child.add_node("prepare_wait", prepare)
    child.add_node("await_human", human)
    child.add_edge(START, "prepare_wait")
    child.add_edge("prepare_wait", "await_human")
    child.add_edge("await_human", END)
    human_graph = child.compile(interrupt_after=["prepare_wait"])

    async def wrapper(value):
        # Reentry intentionally performs only projection and the original call.
        result = await human_graph.ainvoke(value)
        return {"wait_consumption": result["wait_consumption"]}

    async def operation(value):
        visits.append("operation")
        if block_operation is not None:
            await block_operation()
        return {"operation_count": value.get("operation_count", 0) + 1}

    root = StateGraph(FixtureState)
    root.add_node("initialize", lambda _: {})
    root.add_node("operation", operation)
    root.add_node("human", wrapper)
    root.add_node("completion_boundary", lambda _: {"boundary_kind": "completion_candidate", "completion": "candidate"})
    root.add_node("completion_gate", lambda _: {"boundary_kind": "boundary"})
    root.add_node("input_sync", lambda _: {})
    root.add_edge(START, "initialize")
    root.add_edge("initialize", "operation")
    root.add_edge("operation", "human")
    root.add_edge("human", "completion_boundary")
    root.add_edge("completion_boundary", "completion_gate")
    root.add_edge("completion_gate", "input_sync")
    root.add_edge("input_sync", "operation")
    return root.compile(checkpointer=saver, interrupt_before=["operation", "completion_gate", "input_sync"], interrupt_after=["operation", "completion_boundary"])


class GraphAdapterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "checkpoints.db"
        self.identity = GraphIdentity("run-b0", "thread-b0", 1, "b0-risk.v1", 1)
        self.binding = WaitBinding("approval", "approval-b0", 1)
        self.visits = []

    def tearDown(self):
        self.directory.cleanup()

    def initial(self):
        return {"identity": asdict(self.identity), "input_cursor": {"applied_input_seq": 0, "context_revision": 0}, "wait_binding": asdict(self.binding)}

    async def entered(self, driver):
        position = await driver.start(self.initial())
        self.assertEqual(position.next_nodes, ("operation",))
        self.assertEqual(self.visits, [])
        position = await driver.advance(position)
        self.assertEqual(self.visits, ["operation"])
        position = await driver.advance(position)
        self.assertEqual(self.visits, ["operation", "prepare"])
        self.assertFalse(position.waits)
        position = await driver.advance(position)
        self.assertEqual(position.kind, "human_wait")
        self.assertEqual(len(position.waits), 1)
        self.assertTrue(position.waits[0].checkpoint_namespace)
        return position

    async def test_nested_wait_restart_and_three_continue_paths(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = DurableGraphAdapter(compile_fixture(saver, self.visits), saver, self.identity)
            waiting = await self.entered(driver)
            evidence = await driver.inspect_wait(self.binding)
            self.assertEqual(evidence.status, "entered")
            self.assertEqual(evidence.target, waiting.waits[0])
            self.assertTrue((await driver.stop_and_drain(timeout=1)).writers_stopped)

        async with open_checkpoint_store(self.path) as saver:
            driver = DurableGraphAdapter(compile_fixture(saver, self.visits), saver, self.identity)
            restored = await driver.inspect()
            self.assertEqual(restored, waiting)
            intent = ResumeIntent("intent-b0", restored.waits[0], "decision", "artifact-decision")
            completed = await driver.resume(restored, intent)
            self.assertEqual(completed.kind, "completion_candidate")
            self.assertEqual(completed.next_nodes, ("completion_gate",))
            self.assertEqual(self.visits, ["operation", "prepare"])
            self.assertEqual((await driver.inspect_wait(self.binding)).status, "consumed")
            with self.assertRaises(GraphConflict):
                await driver.resume(restored, intent)
            with self.assertRaises(GraphConflict):
                await driver.advance(completed)
            sync = await driver.advance(completed, continuation_id="continue-b0")
            self.assertEqual(sync.next_nodes, ("input_sync",))
            batch = InputBatch("batch-b0", 1, 0, 1, 1, 0, 1, ("input-b0",), hashlib.sha256(b'["input-b0"]').hexdigest(), "artifact-inputs")
            result = await driver.apply_inputs(sync, batch)
            self.assertTrue(result.checkpoint_saved)
            same = await driver.apply_inputs(result.position, batch)
            self.assertEqual(same, result)
            after = await driver.advance(result.position)
            self.assertEqual(self.visits.count("operation"), 2)
            self.assertEqual(after.next_nodes, ("human",))

    async def test_wrong_epoch_start_and_stale_cursor_are_rejected(self):
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_fixture(saver, self.visits)
            driver = DurableGraphAdapter(graph, saver, self.identity)
            position = await driver.start(self.initial())
            with self.assertRaises(GraphConflict):
                await driver.start(self.initial())
            await driver.advance(position)
            with self.assertRaises(GraphConflict):
                await driver.advance(position)
            other = DurableGraphAdapter(graph, saver, replace(self.identity, execution_epoch=2))
            with self.assertRaises(GraphConflict):
                await other.inspect()

    async def test_each_bounded_segment_can_stop_and_reopen_same_epoch_owner(self):
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_fixture(saver, self.visits)
            driver = DurableGraphAdapter(graph, saver, self.identity)
            position = await driver.start(self.initial())

            async def retire_and_reopen(previous, expected):
                evidence = await previous.stop_and_drain(timeout=1)
                self.assertTrue(evidence.driver_stopped and evidence.writers_stopped)
                self.assertEqual(evidence.pending_writes, 0)
                self.assertEqual(evidence.write_failures, 0)
                self.assertEqual(evidence.identity, self.identity)
                self.assertEqual(evidence.checkpoint_id, expected.checkpoint_id)
                with self.assertRaises(GraphConflict):
                    await previous.advance(expected)
                reopened = DurableGraphAdapter(graph, saver, self.identity)
                self.assertEqual(await reopened.inspect(), expected)
                return reopened

            driver = await retire_and_reopen(driver, position)
            position = await driver.advance(position)
            self.assertEqual(self.visits, ["operation"])
            driver = await retire_and_reopen(driver, position)
            position = await driver.advance(position)
            driver = await retire_and_reopen(driver, position)
            position = await driver.advance(position)
            self.assertEqual(position.kind, "human_wait")
            driver = await retire_and_reopen(driver, position)
            wait = await driver.inspect_wait(self.binding)
            self.assertEqual(wait.target, position.waits[0])
            intent = ResumeIntent("segment-intent", position.waits[0], "decision", "decision-ref")
            position = await driver.resume(position, intent)
            self.assertEqual(position.kind, "completion_candidate")
            driver = await retire_and_reopen(driver, position)
            self.assertEqual((await driver.inspect_wait(self.binding)).intent_id, intent.intent_id)
            position = await driver.advance(position, continuation_id="segment-continue")
            self.assertEqual(position.next_nodes, ("input_sync",))
            driver = await retire_and_reopen(driver, position)
            batch = InputBatch("segment-batch", 1, 0, 1, 1, 0, 1, ("input-b0",),
                               hashlib.sha256(b'["input-b0"]').hexdigest(), "inputs-ref")
            applied = await driver.apply_inputs(position, batch)
            driver = await retire_and_reopen(driver, applied.position)
            self.assertEqual(await driver.apply_inputs(applied.position, batch), applied)
            position = await driver.advance(applied.position)
            self.assertEqual(self.visits.count("operation"), 2)
            await retire_and_reopen(driver, position)

    async def test_resume_requires_exact_nested_position_and_wait_kind(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = DurableGraphAdapter(compile_fixture(saver, self.visits), saver, self.identity)
            waiting = await self.entered(driver)
            with self.assertRaises(GraphConflict):
                await driver.advance(waiting)
            wrong = replace(waiting.waits[0], task_id="different-task")
            with self.assertRaises(GraphConflict):
                await driver.resume(waiting, ResumeIntent("intent", wrong, "decision", "artifact"))
            with self.assertRaises(ValueError):
                ResumeIntent("intent", waiting.waits[0], "answer", "artifact")

    async def test_absent_interrupt_is_unverified_not_unentered(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = DurableGraphAdapter(compile_fixture(saver, self.visits), saver, self.identity)
            await driver.start(self.initial())
            evidence = await driver.inspect_wait(self.binding)
            self.assertEqual(evidence.status, "unverified")

    async def test_single_driver_and_cancelled_caller_still_require_drain(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def block():
            entered.set()
            await release.wait()

        async with open_checkpoint_store(self.path) as saver:
            graph = compile_fixture(saver, self.visits, block_operation=block)
            driver = DurableGraphAdapter(graph, saver, self.identity)
            position = await driver.start(self.initial())
            call = asyncio.create_task(driver.advance(position))
            await entered.wait()
            second = DurableGraphAdapter(graph, saver, self.identity)
            with self.assertRaises(RuntimeError):
                await second.advance(position)
            other_evidence = await second.stop_and_drain(timeout=0)
            self.assertFalse(other_evidence.driver_stopped)
            self.assertFalse(other_evidence.writers_stopped)
            call.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await call
            evidence = await driver.stop_and_drain(timeout=0)
            self.assertFalse(evidence.driver_stopped)
            self.assertFalse(evidence.writers_stopped)
            release.set()
            evidence = await driver.stop_and_drain(timeout=2)
            self.assertTrue(evidence.driver_stopped)
            self.assertTrue(evidence.writers_stopped)
            with self.assertRaises(GraphConflict):
                await driver.advance(position)

    async def test_persistent_failed_task_cannot_be_replayed(self):
        effects = []

        async def fail_after_effect():
            effects.append("effect")
            raise RuntimeError("after-effect")

        async with open_checkpoint_store(self.path) as saver:
            driver = DurableGraphAdapter(compile_fixture(saver, self.visits, block_operation=fail_after_effect), saver, self.identity)
            position = await driver.start(self.initial())
            with self.assertRaisesRegex(RuntimeError, "after-effect"):
                await driver.advance(position)
            with self.assertRaises(GraphConflict):
                await driver.inspect()
        async with open_checkpoint_store(self.path) as saver:
            driver = DurableGraphAdapter(compile_fixture(saver, self.visits, block_operation=fail_after_effect), saver, self.identity)
            with self.assertRaises(GraphConflict):
                await driver.inspect()
            with self.assertRaises(GraphConflict):
                await driver.advance(position)
            self.assertEqual(effects, ["effect"])

    async def test_input_batch_saved_before_reply_is_reused_after_restart(self):
        batch = InputBatch("batch-b0", 1, 0, 1, 1, 0, 1, ("input-b0",), hashlib.sha256(b'["input-b0"]').hexdigest(), "artifact-inputs")
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_fixture(saver, self.visits)
            driver = DurableGraphAdapter(graph, saver, self.identity)
            waiting = await self.entered(driver)
            completion = await driver.resume(waiting, ResumeIntent("intent", waiting.waits[0], "decision", "artifact"))
            sync = await driver.advance(completion, continuation_id="continue")
            original = graph.aupdate_state

            async def saved_then_failed(*args, **kwargs):
                await original(*args, **kwargs)
                raise OSError("reply lost after checkpoint commit")

            with patch.object(graph, "aupdate_state", side_effect=saved_then_failed):
                with self.assertRaises(OSError):
                    await driver.apply_inputs(sync, batch)
        async with open_checkpoint_store(self.path) as saver:
            driver = DurableGraphAdapter(compile_fixture(saver, self.visits), saver, self.identity)
            position = await driver.inspect()
            result = await driver.apply_inputs(position, batch)
            self.assertEqual(result.position, position)
            self.assertEqual(self.visits, ["operation", "prepare"])

    async def test_completion_continuation_saved_before_reply_keeps_original_thread(self):
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_fixture(saver, self.visits)
            driver = DurableGraphAdapter(graph, saver, self.identity)
            waiting = await self.entered(driver)
            completion = await driver.resume(waiting, ResumeIntent("intent", waiting.waits[0], "decision", "artifact"))
            original = graph.aupdate_state

            async def saved_then_failed(*args, **kwargs):
                await original(*args, **kwargs)
                raise OSError("reply lost after checkpoint commit")

            with patch.object(graph, "aupdate_state", side_effect=saved_then_failed):
                with self.assertRaises(OSError):
                    await driver.advance(completion, continuation_id="continue")
        async with open_checkpoint_store(self.path) as saver:
            driver = DurableGraphAdapter(compile_fixture(saver, self.visits), saver, self.identity)
            position = await driver.inspect()
            self.assertEqual(position.next_nodes, ("completion_gate",))
            sync = await driver.advance(position)
            self.assertEqual(sync.next_nodes, ("input_sync",))
            self.assertEqual(self.visits, ["operation", "prepare"])

    async def test_cancel_during_actual_driver_checkpoint_waits_for_writer(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async with open_checkpoint_store(self.path) as saver:
            graph = compile_fixture(saver, self.visits)
            driver = DurableGraphAdapter(graph, saver, self.identity)
            position = await driver.start(self.initial())
            original = saver._write

            async def delayed(thread_id, operation):
                async def held():
                    entered.set()
                    await release.wait()
                    return await operation()
                return await original(thread_id, held)

            with patch.object(saver, "_write", side_effect=delayed):
                caller = asyncio.create_task(driver.advance(position))
                await asyncio.wait_for(entered.wait(), 2)
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                evidence = await driver.stop_and_drain(timeout=0)
                self.assertFalse(evidence.driver_stopped)
                self.assertFalse(evidence.writers_stopped)
                self.assertGreater(evidence.pending_writes, 0)
                release.set()
                evidence = await driver.stop_and_drain(timeout=2)
                self.assertTrue(evidence.writers_stopped)
                self.assertEqual(evidence.pending_writes, 0)
                self.assertEqual(self.visits, ["operation"])


if __name__ == "__main__":
    unittest.main()
