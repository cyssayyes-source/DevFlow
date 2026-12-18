"""A consumed child may leave its original interrupt on unfinished wrappers."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import unittest
from unittest.mock import patch

from langgraph.types import StateSnapshot

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.human import WaitRequest
from devflow.agent.tool_cycle import compile_tool_cycle_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.runs.graph import ResumeIntent, WaitBinding
from tests.agent import test_stopped_boundary as fixtures
from tests.agent import test_unstarted_boundary as question_fixtures
from tests.agent.test_human import LedgerRuntime, compile_root
from tests.agent.test_workflows import ToolRuntimeFixture, compile_workflow_root


class ConsumedBoundaryTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.StoppedBoundaryTests.setUp
    runtime = fixtures.StoppedBoundaryTests.runtime

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def driver(self, runtime, saver, *, nested=False):
        if nested:
            graph = compile_workflow_root(saver, compile_tool_cycle_graph(runtime, max_calls=4),
                ("identity", "group_ref"), ("tool_cycle_result", "group_evidence_ref", "wait_consumption"))
        else:
            graph = compile_root(saver, runtime)
        return DurableGraphAdapter(graph, saver, self.identity)

    async def waiting(self, runtime, saver, *, nested=False):
        driver = self.driver(runtime, saver, nested=nested)
        initial = {"identity": asdict(self.identity),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0},
            "group_ref": "group-one", "wait_request": asdict(WaitRequest(
                "request-one", runtime.binding.kind, "proposal-one", 0, 0))}
        position = await driver.start(initial)
        for _ in range(10):
            await driver.stop_and_drain(timeout=5)
            if position.waits:
                return driver, position
            driver = self.driver(runtime, saver, nested=nested)
            position = await driver.advance(position)
        self.fail("Actual human wait was not reached")

    async def consumed(self, runtime, saver, *, nested=False):
        driver, waiting = await self.waiting(runtime, saver, nested=nested)
        with self.assertRaises(GraphConflict):
            await driver.inspect_stopped_boundary(waiting)
        driver = self.driver(runtime, saver, nested=nested)
        intent = ResumeIntent("intent-one", waiting.waits[0],
            "decision" if nested else "answer", "payload-one")
        position = await driver.resume(waiting, intent)
        await driver.stop_and_drain(timeout=5)
        self.assertFalse(position.waits)
        self.assertEqual(position.tasks[-1].node, "post_wait_boundary")
        return driver, position, intent

    async def rows(self, saver):
        result = []
        for table in ("checkpoints", "writes"):
            result.append(tuple(await saver.conn.execute_fetchall("SELECT * FROM " + table + " ORDER BY rowid")))
        return tuple(result)

    async def test_question_consumption_reads_before_confirmation_and_survives_reopen(self):
        runtime = self.runtime(LedgerRuntime)
        runtime.binding = WaitBinding("question", "question-one", 1)
        path = self.root / "question.sqlite3"
        async with open_checkpoint_store(path) as saver:
            driver, position, _ = await self.consumed(runtime, saver)
            before = await self.rows(saver)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.position, position)
            self.assertEqual(facts.control_status, "not_control")
            self.assertIsNone(facts.completion_candidate_ref)
            self.assertIsNone(facts.model_retry)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            self.assertEqual(await self.rows(saver), before)
            self.assertEqual(runtime.after_calls, 0)
            self.assertIsNone(runtime.db.execute("SELECT value FROM receipts WHERE key='consumed'").fetchone())
        async with open_checkpoint_store(path) as saver:
            driver = self.driver(runtime, saver)
            await driver.stop_and_drain(timeout=5)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            runtime.confirm(await driver.inspect_wait(runtime.binding))
            driver = self.driver(runtime, saver)
            completed = await driver.advance(position)
            await driver.stop_and_drain(timeout=5)
            self.assertEqual(completed.kind, "completion_candidate")
            self.assertEqual((await driver.inspect_stopped_boundary(completed)).position, completed)
            self.assertEqual(runtime.after_calls, 1)

    async def test_nested_approval_proves_current_wrappers_without_authorizing_tool(self):
        runtime = self.runtime(ToolRuntimeFixture)
        runtime.calls = ("call-one",)
        runtime.kinds["call-one"] = "approval"
        async with open_checkpoint_store(self.root / "approval.sqlite3") as saver:
            driver, position, _ = await self.consumed(runtime, saver, nested=True)
            before = await self.rows(saver)
            self.assertEqual((await driver.inspect_stopped_boundary(position)).position, position)
            self.assertEqual(await self.rows(saver), before)
            self.assertEqual(runtime.executed, [])
            self.assertEqual(runtime.after_calls, 0)
            self.assertIsNone(runtime.db.execute("SELECT value FROM receipts WHERE key='consumed'").fetchone())

    async def chain(self, driver):
        result = []
        snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
        while True:
            result.append(await driver.saver.aget_tuple(snapshot.config))
            if not isinstance(snapshot.tasks[0].state, StateSnapshot):
                return result
            snapshot = snapshot.tasks[0].state

    async def rewrite_writes(self, saver, record, writes):
        config = record.config["configurable"]
        await saver.conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=?",
            (config["thread_id"], config["checkpoint_ns"], config["checkpoint_id"]))
        await saver.conn.commit()
        by_task = {}
        for task, channel, value in writes:
            by_task.setdefault(task, []).append((channel, value))
        for task, values in by_task.items():
            await saver.aput_writes(record.config, values, task)

    async def test_original_resume_target_receipt_and_each_wrapper_write_are_required(self):
        runtime = self.runtime(ToolRuntimeFixture)
        runtime.calls = ("call-one",)
        runtime.kinds["call-one"] = "approval"
        async with open_checkpoint_store(self.root / "writes.sqlite3") as saver:
            driver, position, _ = await self.consumed(runtime, saver, nested=True)
            records = await self.chain(driver)
            parent = await saver.aget_tuple(records[-1].parent_config)
            original = parent.pending_writes
            changed_sets = [original[:index] + original[index + 1:] for index in range(4)]
            for field, value in (("checkpoint_id", "other"), ("checkpoint_namespace", "other"),
                    ("task_id", "other"), ("interrupt_id", "other"), ("binding", asdict(WaitBinding("approval", "other", 1)))):
                changed = deepcopy(original)
                changed[0][2][0]["target"][field] = value
                changed_sets.append(changed)
            changed = deepcopy(original)
            changed[0][2][0]["intent_id"] = "other-intent"
            changed_sets.append(changed)
            changed = deepcopy(original)
            changed[2][2]["payload_ref"] = "other-payload"
            changed_sets.append(changed)
            changed = deepcopy(original)
            changed[0][2][0]["target"]["binding"]["revision"] = True
            changed_sets.append(changed)
            changed_sets.extend(([("foreign-task", channel, value) for _, channel, value in original],
                [*original, (original[0][0], "__error__", "uncertain")]))
            for changed in changed_sets:
                with self.subTest(writes=changed):
                    await self.rewrite_writes(saver, parent, changed)
                    with self.assertRaises(GraphConflict):
                        await driver.inspect_stopped_boundary(position)
                    await self.rewrite_writes(saver, parent, original)
            for record in records[:-1]:
                task, _, interrupts = record.pending_writes[0]
                for changed in ([], [(task, "__interrupt__", ())],
                        [(task, "__interrupt__", [replace(interrupts[0], id="other")])],
                        [(task, "__interrupt__", [replace(interrupts[0], response_schema={"type": "string"})])],
                        [(task, "__interrupt__", [replace(interrupts[0], value={**interrupts[0].value, "revision": True})])],
                        [(task, "__interrupt__", interrupts * 2)],
                        [("other-task", "__interrupt__", interrupts)],
                        [*record.pending_writes, (task, "wait_consumption", parent.pending_writes[2][2])]):
                    with self.subTest(namespace=record.config, writes=changed):
                        await self.rewrite_writes(saver, record, changed)
                        with self.assertRaises(GraphConflict):
                            await driver.inspect_stopped_boundary(position)
                        await self.rewrite_writes(saver, record, record.pending_writes)
            self.assertEqual((await driver.inspect_stopped_boundary(position)).position, position)
            self.assertEqual(runtime.executed, [])

    async def test_receipt_state_original_ancestry_and_channel_scheduling_cannot_be_replaced(self):
        runtime = self.runtime(LedgerRuntime)
        runtime.binding = WaitBinding("question", "question-one", 1)
        async with open_checkpoint_store(self.root / "state.sqlite3") as saver:
            driver, position, _ = await self.consumed(runtime, saver)
            record = (await self.chain(driver))[-1]
            for mutate in (
                lambda cp: cp["channel_values"].update(wait_protocol_marker="human-wait.v1"),
                lambda cp: cp["channel_values"].update(wait_consumption=None),
                lambda cp: cp["channel_values"]["wait_consumption"].update(kind="decision"),
                lambda cp: cp["channel_values"]["wait_request"].update(proposal_ref="other"),
                lambda cp: cp["channel_values"]["wait_entry"].update(dispatch_id="other"),
                lambda cp: cp["channel_values"]["identity"].update(execution_epoch=True),
                lambda cp: cp["channel_versions"].update(wait_entry=cp["channel_versions"]["wait_consumption"]),
                lambda cp: cp["versions_seen"].update(unrelated={}),
                lambda cp: cp.update(updated_channels=["wait_consumption"]),
                lambda cp: cp.update(v=True),
            ):
                changed = deepcopy(record.checkpoint)
                mutate(changed)
                with self.subTest(mutate=mutate):
                    await saver.aput(record.parent_config, changed, record.metadata, {})
                    with self.assertRaises(GraphConflict):
                        await driver.inspect_stopped_boundary(position)
                    await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            for metadata in ({**record.metadata, "step": record.metadata["step"] + 2},
                    {**record.metadata, "source": "update"}, {**record.metadata, "parents": {"": "other"}}):
                await saver.aput(record.parent_config, record.checkpoint, metadata, {})
                with self.assertRaises(GraphConflict):
                    await driver.inspect_stopped_boundary(position)
                await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            wrong_parent = {"configurable": {**record.parent_config["configurable"], "checkpoint_id": "missing"}}
            await saver.aput(wrong_parent, record.checkpoint, record.metadata, {})
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
            await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            with patch("devflow.agent.consumed_interrupt.version", return_value="new-version"):
                with self.assertRaises(GraphConflict):
                    await driver.inspect_stopped_boundary(position)
            self.assertEqual((await driver.inspect_stopped_boundary(position)).position, position)
            await saver.aput_writes(record.config, [("__resume__", [])], position.tasks[-1].task_id)
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)

    async def test_cancelled_reader_keeps_original_driver_owned_until_actual_read_finishes(self):
        runtime = self.runtime(LedgerRuntime)
        runtime.binding = WaitBinding("question", "question-one", 1)
        entered, release = asyncio.Event(), asyncio.Event()
        async with open_checkpoint_store(self.root / "cancel.sqlite3") as saver:
            driver, position, _ = await self.consumed(runtime, saver)
            original = saver.aget_tuple

            async def delayed(config):
                entered.set()
                await release.wait()
                return await original(config)

            with patch.object(saver, "aget_tuple", side_effect=delayed):
                caller = asyncio.create_task(driver.inspect_stopped_boundary(position))
                try:
                    await asyncio.wait_for(entered.wait(), 5)
                    caller.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await caller
                    with self.assertRaises(RuntimeError):
                        await self.driver(runtime, saver).inspect()
                    self.assertFalse((await driver.stop_and_drain(timeout=0)).writers_stopped)
                finally:
                    release.set()
                    self.assertTrue((await driver.stop_and_drain(timeout=5)).writers_stopped)
            self.assertEqual((await driver.inspect_stopped_boundary(position)).position, position)

    async def test_every_ancestor_requires_original_loop_and_pinned_checkpoint_format(self):
        runtime = self.runtime(ToolRuntimeFixture)
        runtime.calls = ("call-one",)
        runtime.kinds["call-one"] = "approval"
        async with open_checkpoint_store(self.root / "ancestors.sqlite3") as saver:
            driver, position, _ = await self.consumed(runtime, saver, nested=True)
            for record in (await self.chain(driver))[:-1]:
                for metadata in ({**record.metadata, "source": "update"}, {**record.metadata, "step": True},
                        {**record.metadata, "parents": {"unexpected": "checkpoint"}}):
                    await saver.aput(record.parent_config, record.checkpoint, metadata, {})
                    with self.assertRaises(GraphConflict):
                        await driver.inspect_stopped_boundary(position)
                    await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
                for mutate in (lambda cp: cp.update(v=3),
                        lambda cp: cp["channel_versions"].update(identity="broken-version"),
                        lambda cp: cp["versions_seen"].update(other={"identity": "broken-version"})):
                    changed = deepcopy(record.checkpoint)
                    mutate(changed)
                    await saver.aput(record.parent_config, changed, record.metadata, {})
                    with self.assertRaises(GraphConflict):
                        await driver.inspect_stopped_boundary(position)
                    await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            self.assertEqual((await driver.inspect_stopped_boundary(position)).position, position)

    async def test_run_question_normal_return_is_not_an_inherited_control_cause(self):
        runtime = self.runtime()
        runtime.actor_decision = "question"
        runtime.binding = WaitBinding("question", "question-one", 1)
        async with open_checkpoint_store(self.root / "run-question.sqlite3") as saver:
            driver = question_fixtures.UnstartedBoundaryTests.driver(self, runtime, saver)
            position = await driver.start(fixtures.StoppedBoundaryTests.initial(self))
            for _ in range(30):
                position = await driver.advance(position)
                if position.waits:
                    break
            self.assertTrue(position.waits)
            position = await driver.resume(position, ResumeIntent("answer-one", position.waits[0], "answer", "answer-ref"))
            runtime.confirm(await driver.inspect_wait(runtime.binding))
            position = await driver.advance(position)
            await driver.stop_and_drain(timeout=5)
            self.assertEqual(position.next_nodes, ("input_sync",))
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.control_status, "not_control")
            self.assertIsNone(facts.control_reason)
            self.assertIsNone(facts.control_task)
            latest = await saver.aget_tuple(driver.config)
            parent = await saver.aget_tuple(latest.parent_config)
            changed = deepcopy(latest.checkpoint)
            changed["channel_values"]["wait_route"] = "paused"
            await saver.aput(latest.parent_config, changed, latest.metadata, {})
            self.assertEqual((await driver.inspect_stopped_boundary(position)).control_status, "unverified")
            await saver.aput(latest.parent_config, latest.checkpoint, latest.metadata, {})
            for channel in ("wait_route", "wait_consumption", "branch:to:input_sync"):
                await self.rewrite_writes(saver, parent, [write for write in parent.pending_writes if write[1] != channel])
                self.assertEqual((await driver.inspect_stopped_boundary(position)).control_status, "unverified")
                await self.rewrite_writes(saver, parent, parent.pending_writes)
            changed_writes = deepcopy(parent.pending_writes)
            original = changed_writes[0][2][0]
            changed_writes[0][2][0] = replace(original, value={**original.value, "revision": True})
            await self.rewrite_writes(saver, parent, changed_writes)
            self.assertEqual((await driver.inspect_stopped_boundary(position)).control_status, "unverified")
            await self.rewrite_writes(saver, parent, parent.pending_writes)
            snapshot = await driver.graph.aget_state(latest.parent_config, subgraphs=True)
            completed = await saver.aget_tuple(snapshot.tasks[0].state.config)
            changed_child = deepcopy(completed.checkpoint)
            changed_child["channel_values"]["wait_consumption"]["binding"]["revision"] = True
            await saver.aput(completed.parent_config, changed_child, completed.metadata, {})
            self.assertEqual((await driver.inspect_stopped_boundary(position)).control_status, "unverified")
            await saver.aput(completed.parent_config, completed.checkpoint, completed.metadata, {})
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)


if __name__ == "__main__":
    unittest.main()
