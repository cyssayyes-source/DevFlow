"""Distinguish an original not-yet-called child from lost checkpoint history."""

import asyncio
from dataclasses import asdict
import threading
import unittest
from unittest.mock import patch

from langgraph.checkpoint.base import empty_checkpoint

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.run_graph import compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.runs.graph import ResumeIntent, WaitBinding
from tests.agent import test_stopped_boundary as boundary_fixture


class UnstartedBoundaryTests(unittest.IsolatedAsyncioTestCase):
    setUp = boundary_fixture.StoppedBoundaryTests.setUp
    runtime = boundary_fixture.StoppedBoundaryTests.runtime
    initial = boundary_fixture.StoppedBoundaryTests.initial

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def question_runtime(self):
        runtime = self.runtime()
        runtime.actor_decision = "question"
        runtime.binding = WaitBinding("question", "question-one", 1)
        return runtime

    def driver(self, runtime, saver):
        return DurableGraphAdapter(compile_run_graph(runtime, saver, max_tool_calls=4), saver, self.identity)

    async def question_boundary(self, driver):
        position = await driver.start(self.initial())
        for _ in range(25):
            if position.next_nodes == ("human",):
                await driver.stop_and_drain(timeout=5)
                return position
            await driver.stop_and_drain(timeout=5)
            self.assertEqual((await driver.inspect_stopped_boundary(position)).position, position)
            driver = DurableGraphAdapter(driver.graph, driver.saver, self.identity)
            position = await driver.advance(position)
        self.fail("Original question wrapper was not reached")

    async def rows(self, saver):
        result = []
        for table in ("checkpoints", "writes"):
            result.append(tuple(await saver.conn.execute_fetchall("SELECT * FROM " + table + " ORDER BY rowid")))
        return tuple(result)

    async def test_unstarted_question_reads_without_effects_then_enters_and_consumes_original_wait(self):
        runtime = self.question_runtime()
        path = self.root / "question.sqlite3"
        async with open_checkpoint_store(path) as saver:
            driver = self.driver(runtime, saver)
            position = await self.question_boundary(driver)
            driver = self.driver(runtime, saver)
            await driver.stop_and_drain(timeout=5)
            before, requests = await self.rows(saver), tuple(runtime.model_requests)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.control_status, "not_control")
            self.assertIsNone(facts.model_retry)
            self.assertIsNone(facts.completion_candidate_ref)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            self.assertEqual(await self.rows(saver), before)
            self.assertEqual(runtime.prepare_calls, 0)
        async with open_checkpoint_store(path) as saver:
            driver = self.driver(runtime, saver)
            self.assertEqual(await driver.inspect(), position)
            await driver.stop_and_drain(timeout=5)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            for _ in range(5):
                driver = self.driver(runtime, saver)
                position = await driver.advance(position)
                await driver.stop_and_drain(timeout=5)
                if position.kind == "human_wait":
                    break
                await driver.inspect_stopped_boundary(position)
            self.assertEqual(position.kind, "human_wait")
            target = position.waits[0]
            self.assertEqual(target.binding, runtime.binding)
            self.assertTrue(target.checkpoint_namespace.startswith("human:"))
            self.assertEqual((await driver.inspect_wait(runtime.binding)).status, "entered")
            driver = self.driver(runtime, saver)
            intent = ResumeIntent("answer-one", target, "answer", "answer-ref")
            position = await driver.resume(position, intent)
            await driver.stop_and_drain(timeout=5)
            runtime.confirm(await driver.inspect_wait(runtime.binding))
            self.assertEqual(position.tasks[-1].node, "post_wait_boundary")
            self.assertEqual(tuple(runtime.model_requests), requests)

    async def test_orphan_and_descendant_records_reject_but_sibling_history_does_not(self):
        runtime = self.question_runtime()
        async with open_checkpoint_store(self.root / "question.sqlite3") as saver:
            driver = self.driver(runtime, saver)
            position = await self.question_boundary(driver)
            driver = self.driver(runtime, saver)
            await driver.stop_and_drain(timeout=5)
            snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
            namespace = snapshot.tasks[0].state.config["configurable"]["checkpoint_ns"]
            for kind in ("writes", "checkpoints"):
                for suffix in ("", "|nested:other-task"):
                    with self.subTest(kind=kind, suffix=suffix):
                        config = {"configurable": {"thread_id": self.identity.graph_thread_id,
                            "checkpoint_ns": namespace + suffix, "checkpoint_id": "orphan"}}
                        if kind == "writes":
                            await saver.aput_writes(config, [("__interrupt__", ())], "unknown-child")
                        else:
                            checkpoint = empty_checkpoint()
                            checkpoint["channel_values"] = {"identity": {**asdict(self.identity), "execution_epoch": 2}}
                            await saver.aput(config, checkpoint, {"source": "loop", "step": 0, "parents": {}}, {})
                        with self.assertRaises(GraphConflict):
                            await driver.inspect_stopped_boundary(position)
                        await saver.conn.execute("DELETE FROM " + kind + " WHERE thread_id=? AND checkpoint_ns=?",
                            (self.identity.graph_thread_id, namespace + suffix))
                        await saver.conn.commit()
            sibling = {"configurable": {"thread_id": self.identity.graph_thread_id,
                "checkpoint_ns": namespace + "-other", "checkpoint_id": "orphan"}}
            await saver.aput_writes(sibling, [("__interrupt__", ())], "sibling")
            self.assertEqual((await driver.inspect_stopped_boundary(position)).position, position)
            await saver.aput_writes(snapshot.config, [("__interrupt__", ())], snapshot.tasks[0].id)
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)

    async def test_generated_empty_child_requires_exact_shape_saver_and_original_namespace(self):
        runtime = self.question_runtime()
        async with open_checkpoint_store(self.root / "question.sqlite3") as saver:
            driver = self.driver(runtime, saver)
            position = await self.question_boundary(driver)
            driver = self.driver(runtime, saver)
            await driver.stop_and_drain(timeout=5)
            root = await driver.graph.aget_state(driver.config, subgraphs=True)
            task, child = root.tasks[0], root.tasks[0].state
            configurable = child.config["configurable"]
            mutations = (
                child._replace(values={"identity": asdict(self.identity)}),
                child._replace(metadata={}), child._replace(created_at="unexpected"),
                child._replace(parent_config=root.config),
                *(child._replace(config={"configurable": {**configurable, key: value}}) for key, value in (
                    ("thread_id", "other-thread"), ("checkpoint_ns", "human:other-task"),
                    ("__pregel_checkpointer", object()), ("checkpoint_id", ""))),
            )
            for index, changed in enumerate(mutations):
                with self.subTest(mutation=index), patch.object(driver.graph, "aget_state",
                        return_value=root._replace(tasks=(task._replace(state=changed),))):
                    with self.assertRaises(GraphConflict):
                        await driver.inspect_stopped_boundary(position)

    async def test_cancelled_namespace_query_keeps_real_sqlite_work_until_completion(self):
        entered, release = threading.Event(), threading.Event()
        async with open_checkpoint_store(self.root / "question.sqlite3") as saver:
            with self.assertRaises(RuntimeError):
                await saver.namespace_is_unused(self.identity.graph_thread_id, "human:one")
            saver.acquire_driver(self.identity.graph_thread_id)
            def blocked():
                entered.set()
                release.wait(5)
                return 0
            await saver.conn.set_progress_handler(blocked, 1)
            caller = asyncio.create_task(saver.namespace_is_unused(self.identity.graph_thread_id, "human:one"))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                caller.cancel()
                await asyncio.sleep(0.01)
                self.assertFalse(caller.done())
                self.assertTrue(saver.lock.locked())
            finally:
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                await saver.conn.set_progress_handler(None, 0)
                saver.release_driver(self.identity.graph_thread_id)
            saver.acquire_driver(self.identity.graph_thread_id)
            try:
                self.assertTrue(await saver.namespace_is_unused(self.identity.graph_thread_id, "human:one"))
            finally:
                saver.release_driver(self.identity.graph_thread_id)


if __name__ == "__main__":
    unittest.main()
