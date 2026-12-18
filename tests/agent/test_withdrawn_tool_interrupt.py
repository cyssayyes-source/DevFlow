"""A later unentered approval cannot turn an old consumed wait into authority."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import unittest

from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.agent.graph_adapter import GraphConflict
from devflow.application.runs.graph import ResumeIntent
from tests.agent import test_consumed_boundary as consumed_fixtures
from tests.agent import test_tool_interrupt_boundary as tool_fixtures


class WithdrawnApprovalRuntime(tool_fixtures.SeparateApprovalRuntime):
    withdrawal = "recheck"

    async def recheck_wait_entry(self, identity, request, binding, position):
        entry = await super().recheck_wait_entry(identity, request, binding, position)
        if request.request_id == "approval-request:call-two" and self.withdrawal == "recheck":
            return replace(entry, outcome="withdrawn_unentered")
        return entry

    async def inspect_wait_entry(self, identity, entry, position):
        result = await super().inspect_wait_entry(identity, entry, position)
        if entry.binding.wait_id == "wait:approval-request:call-two" and self.withdrawal == "inspect":
            return replace(result, outcome="withdrawn_unentered")
        return result

    async def settle_unentered_wait(self, identity, entry):
        self.put("unentered:" + entry.binding.wait_id, asdict(entry))

    async def after_wait(self, identity, request, consumption, entry):
        if entry.outcome == "withdrawn_unentered":
            self.after_calls += 1
            if consumption is not None or self.receipt("unentered:" + entry.binding.wait_id) != asdict(entry):
                raise ValueError("Fixture withdrawal lacks its original settlement")
            return "input_sync"
        return await super().after_wait(identity, request, consumption, entry)


class WithdrawnToolInterruptTests(unittest.IsolatedAsyncioTestCase):
    setUp = tool_fixtures.ToolInterruptBoundaryTests.setUp
    runtime = tool_fixtures.ToolInterruptBoundaryTests.runtime
    driver = tool_fixtures.ToolInterruptBoundaryTests.driver
    rows = tool_fixtures.ToolInterruptBoundaryTests.rows
    assert_boundary = tool_fixtures.ToolInterruptBoundaryTests.assert_boundary
    next_wait = tool_fixtures.ToolInterruptBoundaryTests.next_wait
    advance_segment = tool_fixtures.ToolInterruptBoundaryTests.advance_segment
    finish = tool_fixtures.ToolInterruptBoundaryTests.finish
    chain = consumed_fixtures.ConsumedBoundaryTests.chain
    rewrite_writes = consumed_fixtures.ConsumedBoundaryTests.rewrite_writes

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def prepared(self, saver, runtime):
        driver = self.driver(runtime, saver, nested=True)
        position = await driver.start({"identity": asdict(self.identity),
            "input_cursor": {"applied_input_seq": 0, "context_revision": 0}, "group_ref": "group-one"})
        await driver.stop_and_drain(timeout=5)
        driver, position, _ = await self.next_wait(driver, position, runtime)
        target = position.waits[0]
        intent = ResumeIntent("intent:call-one", target, "decision", "decision:call-one")
        driver = self.driver(runtime, saver, nested=True)
        position = await driver.resume(position, intent)
        await driver.stop_and_drain(timeout=5)
        evidence = await driver.inspect_wait(target.binding)
        runtime.confirm(evidence)
        runtime.authorize_fixture_call("call-one", evidence)
        for _ in range(12):
            await self.assert_boundary(driver, position, runtime)
            if runtime.executed == ["call-one"] and position.tasks[-1].node == "recheck_wait_entry":
                return driver, position
            driver, position = await self.advance_segment(driver, position, runtime)
        self.fail("Second original approval was not prepared")

    async def test_recheck_withdrawal_closes_second_call_without_consuming_or_executing_it(self):
        runtime = self.runtime(WithdrawnApprovalRuntime)
        async with open_checkpoint_store(self.root / "withdrawn.sqlite3") as saver:
            driver, position = await self.prepared(saver, runtime)
            driver, position = await self.advance_segment(driver, position, runtime)
            self.assertEqual(position.tasks[-1].node, "post_wait_boundary")
            await self.assert_boundary(driver, position, runtime)
            driver, position, seen = await self.finish(driver, position, runtime)
            self.assertIn("close_unexecuted_calls", seen)
            self.assertEqual(runtime.executed, ["call-one"])
            self.assertEqual(runtime.after_calls, 2)
            self.assertIsNone(runtime.receipt("consumed:wait:approval-request:call-two"))
            self.assertIsNone(runtime.receipt("approved:call-two"))
            self.assertEqual(runtime.receipt("call-two")["evidence_ref"], "not-executed-call-two")

    async def test_inspect_withdrawal_reopens_original_post_settlement_boundary(self):
        runtime = self.runtime(WithdrawnApprovalRuntime)
        runtime.withdrawal = "inspect"
        path = self.root / "inspect.sqlite3"
        async with open_checkpoint_store(path) as saver:
            driver, position = await self.prepared(saver, runtime)
            driver, position = await self.advance_segment(driver, position, runtime)
            self.assertEqual(position.tasks[-1].node, "settle_unentered_wait")
            await self.assert_boundary(driver, position, runtime)
            driver, position = await self.advance_segment(driver, position, runtime)
            self.assertEqual(position.tasks[-1].node, "post_wait_boundary")
            facts = await self.assert_boundary(driver, position, runtime)
            self.assertEqual(runtime.after_calls, 1)
        async with open_checkpoint_store(path) as saver:
            driver = self.driver(runtime, saver, nested=True)
            self.assertEqual(await driver.inspect(), position)
            await driver.stop_and_drain(timeout=5)
            self.assertEqual(await self.assert_boundary(driver, position, runtime), facts)
            driver, position, _ = await self.finish(driver, position, runtime)
            self.assertEqual(runtime.executed, ["call-one"])
            self.assertIsNone(runtime.receipt("consumed:wait:approval-request:call-two"))
            self.assertIsNone(runtime.receipt("approved:call-two"))
            self.assertEqual(runtime.receipt("call-two")["evidence_ref"], "not-executed-call-two")

    async def test_withdrawal_requires_original_settlement_entry_and_preparation(self):
        runtime = self.runtime(WithdrawnApprovalRuntime)
        async with open_checkpoint_store(self.root / "mutations.sqlite3") as saver:
            driver, position = await self.prepared(saver, runtime)
            driver, position = await self.advance_segment(driver, position, runtime)
            facts = await self.assert_boundary(driver, position, runtime)
            latest = (await self.chain(driver))[-1]
            settlement = await saver.aget_tuple(latest.parent_config)
            recheck = await saver.aget_tuple(settlement.parent_config)
            preparation = await saver.aget_tuple(recheck.parent_config)
            for record in (settlement, recheck, preparation):
                for index in range(len(record.pending_writes)):
                    with self.subTest(record=record.config, removed=index):
                        await self.rewrite_writes(saver, record,
                            record.pending_writes[:index] + record.pending_writes[index + 1:])
                        with self.assertRaises(GraphConflict):
                            await driver.inspect_stopped_boundary(position)
                        await self.rewrite_writes(saver, record, record.pending_writes)
            for field, value in (("outcome", "enter"), ("dispatch_id", "foreign-dispatch"),
                                 ("binding", {"kind": "approval", "wait_id": "foreign", "revision": 1})):
                changed = deepcopy(latest.checkpoint)
                changed["channel_values"]["wait_entry"][field] = value
                await saver.aput(latest.parent_config, changed, latest.metadata, {})
                with self.assertRaises(GraphConflict):
                    await driver.inspect_stopped_boundary(position)
                await saver.aput(latest.parent_config, latest.checkpoint, latest.metadata, {})
            await saver.aput_writes(latest.config, [("__resume__", [{"intent_id": "foreign"}])], "foreign-task")
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
            await self.rewrite_writes(saver, latest, [])
            self.assertEqual(await self.assert_boundary(driver, position, runtime), facts)
            self.assertEqual(runtime.executed, ["call-one"])
            self.assertIsNone(runtime.receipt("consumed:wait:approval-request:call-two"))

    async def test_withdrawal_rejects_resume_writes_and_still_needs_first_consumption(self):
        runtime = self.runtime(WithdrawnApprovalRuntime)
        runtime.withdrawal = "inspect"
        async with open_checkpoint_store(self.root / "original-consumption.sqlite3") as saver:
            driver, position = await self.prepared(saver, runtime)
            driver, position = await self.advance_segment(driver, position, runtime)
            driver, position = await self.advance_segment(driver, position, runtime)
            facts = await self.assert_boundary(driver, position, runtime)
            records = await self.chain(driver)
            settlement = await saver.aget_tuple(records[-1].parent_config)
            awaiting = await saver.aget_tuple(settlement.parent_config)
            task_id = awaiting.pending_writes[0][0]
            original_interrupt = records[0].pending_writes[0][2][0]
            for channel, value in (("__resume__", [{"intent_id": "invented"}]),
                                   ("__interrupt__", [original_interrupt])):
                await self.rewrite_writes(saver, awaiting, [*awaiting.pending_writes, (task_id, channel, value)])
                with self.assertRaises(GraphConflict):
                    await driver.inspect_stopped_boundary(position)
                await self.rewrite_writes(saver, awaiting, awaiting.pending_writes)
            current = records[1]
            for _ in range(16):
                previous = await driver.graph.aget_state(current.parent_config, subgraphs=True)
                current = await saver.aget_tuple(previous.config)
                if previous.next == ("approval",) and previous.interrupts:
                    completed = await saver.aget_tuple(previous.tasks[0].state.config)
                    post = await saver.aget_tuple(completed.parent_config)
                    first_await = await saver.aget_tuple(post.parent_config)
                    break
            else:
                self.fail("Original consumed approval lineage was not retained")
            await self.rewrite_writes(saver, first_await,
                [write for write in first_await.pending_writes if write[1] != "wait_consumption"])
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
            await self.rewrite_writes(saver, first_await, first_await.pending_writes)
            self.assertEqual(await self.assert_boundary(driver, position, runtime), facts)
            self.assertEqual(runtime.executed, ["call-one"])
            self.assertIsNone(runtime.receipt("approved:call-two"))


if __name__ == "__main__":
    unittest.main()
