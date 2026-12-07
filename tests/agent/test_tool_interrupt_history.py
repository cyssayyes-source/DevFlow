"""Corrupt original persisted approval lineage without granting new tool rights."""

import asyncio
from copy import deepcopy
import unittest
from unittest.mock import patch

from devflow.agent.graph_adapter import GraphConflict
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from tests.agent import test_consumed_boundary as fixtures
from tests.agent.test_workflows import ToolRuntimeFixture


class ToolInterruptHistoryTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.ConsumedBoundaryTests.setUp
    runtime = fixtures.ConsumedBoundaryTests.runtime
    driver = fixtures.ConsumedBoundaryTests.driver
    waiting = fixtures.ConsumedBoundaryTests.waiting
    consumed = fixtures.ConsumedBoundaryTests.consumed
    chain = fixtures.ConsumedBoundaryTests.chain
    rewrite_writes = fixtures.ConsumedBoundaryTests.rewrite_writes

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def continued(self, saver, *, segments=1):
        runtime = self.runtime(ToolRuntimeFixture)
        runtime.calls = ("call-one",)
        runtime.kinds["call-one"] = "approval"
        driver, position, _ = await self.consumed(runtime, saver, nested=True)
        runtime.confirm(await driver.inspect_wait(runtime.binding))
        runtime.approved = True
        for _ in range(segments):
            driver = self.driver(runtime, saver, nested=True)
            position = await driver.advance(position)
            await driver.stop_and_drain(timeout=5)
        return runtime, driver, position

    async def test_missing_human_receipts_completed_child_writes_and_changed_output_refuse(self):
        async with open_checkpoint_store(self.root / "original.sqlite3") as saver:
            runtime, driver, position = await self.continued(saver)
            current = (await self.chain(driver))[-1]
            approval = await saver.aget_tuple(current.parent_config)
            snapshot = await driver.graph.aget_state(current.parent_config, subgraphs=True)
            complete = await saver.aget_tuple(snapshot.tasks[0].state.config)
            post = await saver.aget_tuple(complete.parent_config)
            awaiting = await saver.aget_tuple(post.parent_config)
            original_facts = await driver.inspect_stopped_boundary(position)
            for record in (approval, post, awaiting):
                for index in range(len(record.pending_writes)):
                    with self.subTest(record=record.config, removed=index):
                        changed = record.pending_writes[:index] + record.pending_writes[index + 1:]
                        await self.rewrite_writes(saver, record, changed)
                        with self.assertRaises(GraphConflict):
                            await driver.inspect_stopped_boundary(position)
                        await self.rewrite_writes(saver, record, record.pending_writes)
            changed = deepcopy(complete.checkpoint)
            changed["channel_values"]["wait_consumption"]["payload_ref"] = "foreign-payload"
            await saver.aput(complete.parent_config, changed, complete.metadata, {})
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
            await saver.aput(complete.parent_config, complete.checkpoint, complete.metadata, {})
            await saver.aput_writes(complete.config, [("__error__", "unknown")], "foreign-task")
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
            await self.rewrite_writes(saver, complete, [])
            self.assertEqual(await driver.inspect_stopped_boundary(position), original_facts)
            self.assertEqual(runtime.executed, [])

    async def test_intervening_task_state_writes_versions_and_parent_must_be_exact(self):
        async with open_checkpoint_store(self.root / "later.sqlite3") as saver:
            runtime, driver, position = await self.continued(saver, segments=3)
            self.assertEqual(position.tasks[-1].node, "verify_message_group")
            self.assertEqual(runtime.executed, ["call-one"])
            latest = (await self.chain(driver))[-1]
            records = [latest]
            for _ in range(3):
                records.append(await saver.aget_tuple(records[-1].parent_config))
            facts = await driver.inspect_stopped_boundary(position)
            for record in records[:3]:
                for mutate in (
                    lambda cp: cp["channel_values"].update(group_ref="other-group"),
                    lambda cp: cp["channel_values"].update(wait_route="stopping"),
                    lambda cp: cp["channel_values"].update(call_index=99),
                    lambda cp: cp["channel_versions"].update(group_ref=cp["channel_versions"]["call_index"]),
                    lambda cp: cp["versions_seen"].update(other_node={}),
                    lambda cp: cp.update(updated_channels=[]),
                ):
                    changed = deepcopy(record.checkpoint)
                    mutate(changed)
                    with self.subTest(record=record.config, mutate=mutate):
                        await saver.aput(record.parent_config, changed, record.metadata, {})
                        with self.assertRaises(GraphConflict):
                            await driver.inspect_stopped_boundary(position)
                        await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            for record in records[1:]:
                for changed in (record.pending_writes[:-1],
                        [("foreign-task", channel, value) for _, channel, value in record.pending_writes],
                        [*record.pending_writes, (record.pending_writes[0][0], "wait_route", "proceed")]):
                    await self.rewrite_writes(saver, record, changed)
                    with self.assertRaises(GraphConflict):
                        await driver.inspect_stopped_boundary(position)
                    await self.rewrite_writes(saver, record, record.pending_writes)
            wrong = {"configurable": {**latest.parent_config["configurable"],
                "checkpoint_id": records[-1].checkpoint["id"]}}
            await saver.aput(wrong, latest.checkpoint, latest.metadata, {})
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
            await saver.aput(latest.parent_config, latest.checkpoint, latest.metadata, {})
            with patch("devflow.agent.tool_interrupt_history.MAX_HISTORY_CHECKPOINTS", 1):
                with self.assertRaises(GraphConflict):
                    await driver.inspect_stopped_boundary(position)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            self.assertEqual(runtime.executed, ["call-one"])

    async def test_cancelled_history_read_retains_original_owner_and_actual_read(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async with open_checkpoint_store(self.root / "cancellation.sqlite3") as saver:
            runtime, driver, position = await self.continued(saver, segments=2)
            original = saver.aget_tuple
            latest = (await self.chain(driver))[-1]
            target = latest.parent_config["configurable"]["checkpoint_id"]

            async def delayed(config):
                if config["configurable"].get("checkpoint_id") == target:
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
                        await self.driver(runtime, saver, nested=True).inspect()
                    self.assertFalse((await driver.stop_and_drain(timeout=0)).writers_stopped)
                finally:
                    release.set()
                    self.assertTrue((await driver.stop_and_drain(timeout=5)).writers_stopped)
            self.assertEqual((await driver.inspect_stopped_boundary(position)).position, position)
            self.assertEqual(runtime.executed, [])

    async def test_consumption_does_not_override_denial_or_stale_remaining_calls(self):
        for disposition in ("denied", "stale"):
            with self.subTest(disposition=disposition):
                runtime = ToolRuntimeFixture(self.root / (disposition + "-ledger.sqlite3"))
                self.addCleanup(runtime.close)
                runtime.calls = ("call-one",) if disposition == "denied" else ("call-one", "call-two")
                runtime.kinds["call-one"] = "approval"
                async with open_checkpoint_store(self.root / (disposition + ".sqlite3")) as saver:
                    driver, position, _ = await self.consumed(runtime, saver, nested=True)
                    runtime.confirm(await driver.inspect_wait(runtime.binding))
                    if disposition == "denied":
                        runtime.kinds["call-one"] = "denied"
                    else:
                        runtime.approved = True
                        runtime.invalidate_after_first = True
                    observed_nodes = []
                    for _ in range(12):
                        self.assertEqual((await driver.inspect_stopped_boundary(position)).position, position)
                        observed_nodes.append(position.tasks[-1].node)
                        if position.kind == "completion_candidate":
                            break
                        driver = self.driver(runtime, saver, nested=True)
                        position = await driver.advance(position)
                        await driver.stop_and_drain(timeout=5)
                    self.assertEqual(position.kind, "completion_candidate")
                    if disposition == "denied":
                        self.assertIn("record_denied", observed_nodes)
                        self.assertEqual(runtime.executed, [])
                    else:
                        self.assertIn("close_unexecuted_calls", observed_nodes)
                        self.assertEqual(runtime.executed, ["call-one"])


if __name__ == "__main__":
    unittest.main()
