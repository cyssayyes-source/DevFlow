"""Real checkpoint continuation with explicit fixture-only tool authorization.

The HumanGraph receipt is confirmed before the fixture's approval flag changes.
These tests use no production approval policy, process takeover, or tool I/O.
"""

import asyncio
from dataclasses import asdict
import json
import unittest

from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.agent.graph_adapter import GraphConflict
from devflow.runtime.ports.agent import ToolCallState, WaitEntry, WaitRequest
from devflow.runtime.ports.graph import ResumeIntent, WaitBinding
from tests.agent import test_consumed_boundary as boundary_fixtures
from tests.agent import test_workflows as workflow_fixtures


class SeparateApprovalRuntime(workflow_fixtures.ToolRuntimeFixture):
    """Fixture policy requires a distinct durable confirmation for each call."""

    def receipt(self, key):
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        return None if row is None else json.loads(row[0])

    async def inspect_tool_call(self, identity, group, call_id):
        if self.receipt(call_id) is not None:
            return await super().inspect_tool_call(identity, group, call_id)
        if self.receipt("approved:" + call_id) is not None:
            return ToolCallState(call_id, "execute", "policy-evidence")
        return ToolCallState(call_id, "approval", "policy-evidence", WaitRequest(
            "approval-request:" + call_id, "approval", "proposal:" + call_id, 0, 0))

    async def prepare_wait(self, identity, request):
        binding = WaitBinding("approval", "wait:" + request.request_id, 1)
        self.prepare_calls += 1
        self.put("prepare:" + binding.wait_id, {
            "identity": asdict(identity), "request": asdict(request), "binding": asdict(binding)})
        return binding

    async def recheck_wait_entry(self, identity, request, binding, position):
        if position.identity != identity:
            raise ValueError("Fixture wait entry changed its graph identity")
        self.entry_positions.append(position)
        return WaitEntry(binding, "dispatch:" + binding.wait_id, "enter", "evidence:" + binding.wait_id)

    def confirm(self, evidence):
        if evidence.status != "consumed":
            raise ValueError("Fixture confirmation requires original graph consumption")
        self.put("consumed:" + evidence.binding.wait_id, evidence.intent_id)

    def authorize_fixture_call(self, call_id, evidence):
        expected = WaitBinding("approval", "wait:approval-request:" + call_id, 1)
        if (evidence.binding != expected
                or self.receipt("consumed:" + expected.wait_id) != evidence.intent_id):
            raise ValueError("Fixture call approval lacks its own confirmed wait")
        self.put("approved:" + call_id, {"binding": asdict(expected), "intent_id": evidence.intent_id})

    async def after_wait(self, identity, request, consumption, entry):
        self.after_calls += 1
        prepared = self.receipt("prepare:" + entry.binding.wait_id)
        if (prepared != {"identity": asdict(identity), "request": asdict(request), "binding": asdict(entry.binding)}
                or consumption is None or consumption.binding != entry.binding
                or self.receipt("consumed:" + entry.binding.wait_id) != consumption.intent_id):
            raise ValueError("Fixture post-wait route lacks its own original confirmation")
        return "proceed"


class ToolInterruptBoundaryTests(unittest.IsolatedAsyncioTestCase):
    setUp = boundary_fixtures.ConsumedBoundaryTests.setUp
    runtime = boundary_fixtures.ConsumedBoundaryTests.runtime
    driver = boundary_fixtures.ConsumedBoundaryTests.driver
    waiting = boundary_fixtures.ConsumedBoundaryTests.waiting
    consumed = boundary_fixtures.ConsumedBoundaryTests.consumed
    rows = boundary_fixtures.ConsumedBoundaryTests.rows

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def assert_boundary(self, driver, position, runtime):
        before = await self.rows(driver.saver)
        executed, after_calls = list(runtime.executed), runtime.after_calls
        facts = await driver.inspect_stopped_boundary(position)
        self.assertEqual(facts.position, position)
        self.assertEqual(facts.control_status, "not_control")
        self.assertIsNone(facts.control_reason)
        self.assertIsNone(facts.control_task)
        self.assertIsNone(facts.model_retry)
        self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
        self.assertEqual(await self.rows(driver.saver), before)
        self.assertEqual(runtime.executed, executed)
        self.assertEqual(runtime.after_calls, after_calls)
        return facts

    async def confirm_fixture_approval(self, driver, position, intent, runtime):
        self.assertEqual(len(position.tasks), 3)
        self.assertEqual(position.tasks[-1].node, "post_wait_boundary")
        self.assertEqual(runtime.executed, [])
        self.assertEqual(runtime.after_calls, 0)
        self.assertFalse(runtime.approved)
        await self.assert_boundary(driver, position, runtime)
        evidence = await driver.inspect_wait(runtime.binding)
        self.assertEqual(evidence.status, "consumed")
        self.assertEqual(evidence.intent_id, intent.intent_id)
        self.assertEqual(evidence.position, position)
        runtime.confirm(evidence)
        receipt = runtime.db.execute("SELECT value FROM receipts WHERE key='consumed'").fetchone()
        self.assertEqual(json.loads(receipt[0]), intent.intent_id)
        # This is the test ledger's explicit decision, not graph-derived authority.
        runtime.approved = True

    async def advance_segment(self, driver, position, runtime):
        await self.assert_boundary(driver, position, runtime)
        next_driver = self.driver(runtime, driver.saver, nested=True)
        next_position = await next_driver.advance(position)
        drained = await next_driver.stop_and_drain(timeout=5)
        self.assertTrue(drained.driver_stopped)
        self.assertTrue(drained.writers_stopped)
        self.assertFalse(next_position.waits)
        self.assertEqual(next_position.identity, position.identity)
        return next_driver, next_position

    async def finish(self, driver, position, runtime):
        seen = []
        for _ in range(20):
            seen.append(position.tasks[-1].node)
            if position.kind == "completion_candidate":
                facts = await self.assert_boundary(driver, position, runtime)
                self.assertEqual(facts.completion_candidate_ref, "fixture")
                return driver, position, seen
            driver, position = await self.advance_segment(driver, position, runtime)
        self.fail("Original fixed tool group did not reach its completion boundary")

    async def test_single_approved_call_inspects_each_stopped_segment_without_reexecution(self):
        runtime = self.runtime(workflow_fixtures.ToolRuntimeFixture)
        runtime.calls = ("call-one",)
        runtime.kinds["call-one"] = "approval"
        async with open_checkpoint_store(self.root / "single.sqlite3") as saver:
            driver, position, intent = await self.consumed(runtime, saver, nested=True)
            await self.confirm_fixture_approval(driver, position, intent, runtime)
            driver, position, seen = await self.finish(driver, position, runtime)
            self.assertIn("inspect_call", seen)
            self.assertIn("execute_one_tool", seen)
            self.assertIn("verify_message_group", seen)
            self.assertEqual(runtime.executed, ["call-one"])
            self.assertEqual(runtime.after_calls, 1)
            self.assertEqual(runtime.calls, ("call-one",))
            await self.assert_boundary(driver, position, runtime)
            self.assertEqual(runtime.executed, ["call-one"])

    async def test_fixed_multicall_group_reopens_original_position_after_first_result(self):
        runtime = self.runtime(workflow_fixtures.ToolRuntimeFixture)
        runtime.calls = ("call-one", "call-two")
        runtime.kinds["call-one"] = "approval"
        path = self.root / "multiple.sqlite3"
        async with open_checkpoint_store(path) as saver:
            driver, position, intent = await self.consumed(runtime, saver, nested=True)
            await self.confirm_fixture_approval(driver, position, intent, runtime)
            original_root = position.checkpoint_id
            for _ in range(10):
                driver, position = await self.advance_segment(driver, position, runtime)
                if runtime.executed == ["call-one"]:
                    break
            else:
                self.fail("First original tool call did not reach its durable result")
            self.assertEqual(position.checkpoint_id, original_root)
            self.assertEqual(position.tasks[-1].node, "inspect_call")
            facts = await self.assert_boundary(driver, position, runtime)
            original_store = saver.store_instance_id

        # Reopening the same store/epoch is not evidence of cross-process takeover.
        async with open_checkpoint_store(path) as saver:
            self.assertNotEqual(saver.store_instance_id, original_store)
            driver = self.driver(runtime, saver, nested=True)
            self.assertEqual(await driver.inspect(), position)
            drained = await driver.stop_and_drain(timeout=5)
            self.assertTrue(drained.driver_stopped)
            self.assertTrue(drained.writers_stopped)
            self.assertEqual(await self.assert_boundary(driver, position, runtime), facts)
            self.assertEqual(runtime.executed, ["call-one"])
            driver, position, seen = await self.finish(driver, position, runtime)
            self.assertIn("execute_one_tool", seen)
            self.assertEqual(runtime.calls, ("call-one", "call-two"))
            self.assertEqual(runtime.executed, ["call-one", "call-two"])
            self.assertEqual(runtime.after_calls, 1)
            await self.assert_boundary(driver, position, runtime)
            self.assertEqual(runtime.executed, ["call-one", "call-two"])

    async def next_wait(self, driver, position, runtime):
        seen = []
        for _ in range(20):
            seen.append(position.tasks[-1].node)
            if position.waits:
                self.assertEqual(len(position.waits), 1)
                evidence = await driver.inspect_wait(position.waits[0].binding)
                self.assertEqual(evidence.status, "entered")
                self.assertEqual(evidence.position, position)
                return driver, position, seen
            await self.assert_boundary(driver, position, runtime)
            driver = self.driver(runtime, driver.saver, nested=True)
            position = await driver.advance(position)
            drained = await driver.stop_and_drain(timeout=5)
            self.assertTrue(drained.driver_stopped)
            self.assertTrue(drained.writers_stopped)
        self.fail("Original next call did not reach its own Human interrupt")

    async def test_second_call_requires_its_own_resume_and_confirmation_after_old_interrupt(self):
        runtime = self.runtime(SeparateApprovalRuntime)
        self.assertEqual(runtime.calls, ("call-one", "call-two"))
        async with open_checkpoint_store(self.root / "two-approvals.sqlite3") as saver:
            driver = self.driver(runtime, saver, nested=True)
            position = await driver.start({"identity": asdict(self.identity),
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0}, "group_ref": "group-one"})
            await driver.stop_and_drain(timeout=5)
            bindings, all_nodes = [], []
            for index, call_id in enumerate(runtime.calls):
                driver, position, seen = await self.next_wait(driver, position, runtime)
                all_nodes.extend(seen)
                target = position.waits[0]
                self.assertEqual(target.binding, WaitBinding("approval", "wait:approval-request:" + call_id, 1))
                self.assertNotIn(target.binding, bindings)
                bindings.append(target.binding)
                self.assertEqual(runtime.executed, list(runtime.calls[:index]))
                self.assertIsNone(runtime.receipt("consumed:" + target.binding.wait_id))
                self.assertIsNone(runtime.receipt("approved:" + call_id))
                with self.assertRaises(GraphConflict):
                    await driver.inspect_stopped_boundary(position)
                intent = ResumeIntent("intent:" + call_id, target, "decision", "decision:" + call_id)
                driver = self.driver(runtime, saver, nested=True)
                position = await driver.resume(position, intent)
                drained = await driver.stop_and_drain(timeout=5)
                self.assertTrue(drained.driver_stopped)
                self.assertTrue(drained.writers_stopped)
                self.assertEqual(position.tasks[-1].node, "post_wait_boundary")
                await self.assert_boundary(driver, position, runtime)
                self.assertEqual(runtime.executed, list(runtime.calls[:index]))
                self.assertIsNone(runtime.receipt("consumed:" + target.binding.wait_id))
                self.assertIsNone(runtime.receipt("approved:" + call_id))
                evidence = await driver.inspect_wait(target.binding)
                self.assertEqual(evidence.status, "consumed")
                self.assertEqual(evidence.intent_id, intent.intent_id)
                self.assertEqual(evidence.position, position)
                runtime.confirm(evidence)
                runtime.authorize_fixture_call(call_id, evidence)
                self.assertEqual(runtime.receipt("approved:" + call_id), {
                    "binding": asdict(target.binding), "intent_id": intent.intent_id})
            driver, position, seen = await self.finish(driver, position, runtime)
            self.assertEqual(all_nodes.count("recheck_wait_entry"), 2)
            self.assertEqual(runtime.executed, ["call-one", "call-two"])
            self.assertEqual(runtime.after_calls, 2)
            self.assertEqual(runtime.receipt("consumed:" + bindings[0].wait_id), "intent:call-one")
            self.assertEqual(runtime.receipt("consumed:" + bindings[1].wait_id), "intent:call-two")
            self.assertEqual(position.kind, "completion_candidate")


if __name__ == "__main__":
    unittest.main()
