"""State12 approval ancestry with fixture policy, not production tool authority."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import unittest

from devflow.agent.adopted_successor_run import compile_compaction_adopted_run_graph
from devflow.agent.graph_adapter import GraphConflict
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.agent.successor_run import compile_compaction_successor_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.runtime.ports.compaction_link import SUCCESSOR_GRAPH_VERSION, SUCCESSOR_STATE_VERSION
from devflow.runtime.ports.graph import ResumeIntent
from tests.agent import test_compaction_fallback_run as fallback_support
from tests.agent.test_withdrawn_tool_interrupt import WithdrawnApprovalRuntime


class ApprovalFallbackFixture(WithdrawnApprovalRuntime, fallback_support.FallbackFixture):
    withdrawal = "none"
    compaction_disabled = False

    async def load_compaction_request(self, identity, request):
        self.selected = not self.compaction_disabled and request.role == "actor" and (
            self.binding is None or self.binding.original_request == request)
        return await super().load_compaction_request(identity, request)

    async def after_wait(self, *args):
        await super().after_wait(*args)
        return self.route


class FallbackToolApprovalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = fallback_support.FallbackRunTests()
        self.base.addCleanup = self.addCleanup
        self.base.setUp()
        self.f = self.base.f
        self.f.runtime = ApprovalFallbackFixture(self.f.root / "approval-receipts.sqlite3")
        self.addCleanup(self.f.runtime.close)
        self.f.runtime.maximum = 3
        self.f.runtime.checkpoints = True
        self.advance_unchecked = self.f.advance
        self.f.advance = self.advance

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def assert_boundary(self, driver, position):
        if position.waits:
            return
        before = await self.f.rows(driver.saver)
        receipts = tuple(self.f.runtime.db.execute("SELECT * FROM receipts ORDER BY key"))
        facts = await driver.inspect_stopped_boundary(position)
        self.assertEqual(facts.position, position)
        self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
        self.assertEqual(await self.f.rows(driver.saver), before)
        self.assertEqual(tuple(self.f.runtime.db.execute("SELECT * FROM receipts ORDER BY key")), receipts)

    async def advance(self, saver, position):
        result = await self.advance_unchecked(saver, position)
        await self.assert_boundary(self.f.runtime.driver, result)
        return result

    async def assert_bad_control_marker_refused(self, driver, position):
        saver = driver.saver
        snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
        record = await saver.aget_tuple(snapshot.tasks[0].state.config)
        changed = deepcopy(record.checkpoint)
        changed["channel_values"]["tool_control_protocol"] = "foreign"
        await saver.aput(record.parent_config, changed, record.metadata, {})
        try:
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
        finally:
            await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
        config = record.config["configurable"]
        await saver.aput_writes(record.config, [("__resume__", "foreign")], "foreign-task")
        try:
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
        finally:
            await saver.conn.execute("DELETE FROM writes WHERE thread_id=? AND checkpoint_ns=? AND checkpoint_id=? AND task_id=?",
                (config["thread_id"], config["checkpoint_ns"], config["checkpoint_id"], "foreign-task"))
            await saver.conn.commit()
        await self.assert_boundary(driver, position)

    async def test_original_fallback_actor_keeps_two_approvals_across_pause_and_reopen(self):
        f, runtime = self.f, self.f.runtime
        async with open_checkpoint_store(f.path) as saver:
            position = await self.base.send_boundary(saver)
            binding = runtime.prepared_fallback
            self.assertEqual(binding.preparation.request.role, "actor")
            self.assertEqual(binding.preparation.ordinal, 3)
            self.assertEqual(binding.fallback.result.preparation.ordinal, 2)
            position = await f.until(saver, position, lambda item: bool(item.waits))
            self.assertEqual(runtime.model_requests, ["planner", "actor"])
            self.assertEqual((len(runtime.attempts), len(runtime.fallback_attempts)), (2, 1))
            self.assertEqual(runtime.executed, [])
        bindings = []
        for index, call_id in enumerate(runtime.calls):
            async with open_checkpoint_store(f.path) as saver:
                position = await f.until(saver, position, lambda item: bool(item.waits))
                target = position.waits[0]
                self.assertNotIn(target.binding, bindings)
                bindings.append(target.binding)
                driver = self.base.driver(saver)
                try:
                    position = await driver.resume(position, ResumeIntent(
                        "intent:" + call_id, target, "decision", "decision:" + call_id))
                finally:
                    await f.stop(driver)
                evidence = await driver.inspect_wait(target.binding)
                runtime.confirm(evidence)
                runtime.authorize_fixture_call(call_id, evidence)
                runtime.route = "paused"
                position = await f.advance(saver, position)
                self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
                await self.assert_bad_control_marker_refused(runtime.driver, position)
                saved = await f.rows(saver)
            async with open_checkpoint_store(f.path) as saver:
                driver = self.base.driver(saver)
                self.assertEqual(await driver.inspect(), position)
                await f.stop(driver)
                await self.assert_boundary(driver, position)
                self.assertEqual(await f.rows(saver), saved)
                position = await f.advance(saver, position)
                self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
                self.assertEqual(runtime.executed, list(runtime.calls[:index]))
                runtime.route = "proceed"
                position = await f.until(saver, position, lambda _: len(runtime.executed) == index + 1)
                self.assertEqual(runtime.receipt("consumed:" + target.binding.wait_id), "intent:" + call_id)
                self.assertEqual((len(runtime.attempts), len(runtime.fallback_attempts)), (2, 1))
                values = (await runtime.driver.graph.aget_state(runtime.driver.config)).values
                self.assertEqual(values["compaction_outcome"], asdict(binding.fallback.result.outcome))
                self.assertEqual(values["model_request"], asdict(binding.preparation.request))
        async with open_checkpoint_store(f.path) as saver:
            position = await f.until(saver, position, lambda item: item.next_nodes == ("loop_limit_gate",))
            proof = await StoppedModelLoopReader(runtime.driver).inspect_model_loop_limit(position)
            self.assertEqual(proof.limit.consumed_loops, 3)
            self.assertEqual(runtime.executed, list(runtime.calls))
            self.assertEqual(runtime.model_requests, ["planner", "actor"])
            self.assertEqual((len(runtime.attempts), len(runtime.fallback_attempts), runtime.adoption_calls), (2, 1, 0))

    async def legacy_version_gate(self, adopted):
        f, runtime = self.f, self.f.runtime
        runtime.compaction_disabled = True
        runtime.maximum = 2
        if adopted:
            f.identity = replace(f.identity, graph_version=ADOPTED_GRAPH_VERSION, state_schema_version=ADOPTED_STATE_VERSION)
        else:
            f.identity = replace(f.identity, graph_version=SUCCESSOR_GRAPH_VERSION, state_schema_version=SUCCESSOR_STATE_VERSION)

        def graph(saver):
            args = dict(logical_runtime=runtime, retry_resolver=runtime, compaction_runtime=runtime,
                        successor_runtime=runtime, max_tool_calls=4)
            if adopted:
                return compile_compaction_adopted_run_graph(runtime, saver, adoption_runtime=runtime, **args)
            return compile_compaction_successor_run_graph(runtime, saver, **args)

        self.base.graph = graph
        async with open_checkpoint_store(f.path) as saver:
            position = await f.until(saver, await f.start(saver), lambda item: bool(item.waits))
            target = position.waits[0]
            driver = self.base.driver(saver)
            try:
                position = await driver.resume(position, ResumeIntent("first-intent", target, "decision", "first-decision"))
            finally:
                await f.stop(driver)
            evidence = await driver.inspect_wait(target.binding)
            runtime.confirm(evidence)
            runtime.authorize_fixture_call(runtime.calls[0], evidence)
            runtime.route = "paused"
            position = await f.advance(saver, position)
            self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
            await self.assert_bad_control_marker_refused(runtime.driver, position)
            self.assertEqual(runtime.executed, [])
            self.assertEqual((runtime.successor_attempts, runtime.fallback_attempts, runtime.adoption_calls), ([], [], 0))
            saved = await f.rows(saver)
        async with open_checkpoint_store(f.path) as saver:
            driver = self.base.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await f.stop(driver)
            await self.assert_boundary(driver, position)
            self.assertEqual(await f.rows(saver), saved)
            runtime.route = "input_sync"
            position = await f.until(saver, position, lambda item: item.next_nodes == ("input_sync",))
            self.assertEqual(runtime.executed, [])
            self.assertEqual(len(runtime.attempts), 2)
            for call in runtime.calls:
                self.assertEqual(runtime.receipt(call)["evidence_ref"], "not-executed-" + call)

    async def test_state10_original_unselected_tool_group_remains_retained(self):
        await self.legacy_version_gate(False)

    async def test_state11_original_unselected_tool_group_remains_retained(self):
        await self.legacy_version_gate(True)

    async def withdrawn_second_approval(self, withdrawal):
        f, runtime = self.f, self.f.runtime
        runtime.withdrawal = withdrawal
        async with open_checkpoint_store(f.path) as saver:
            position = await f.until(saver, await self.base.send_boundary(saver), lambda item: bool(item.waits))
            first = position.waits[0]
            driver = self.base.driver(saver)
            try:
                position = await driver.resume(position, ResumeIntent("intent:first", first, "decision", "decision:first"))
            finally:
                await f.stop(driver)
            evidence = await driver.inspect_wait(first.binding)
            runtime.confirm(evidence)
            runtime.authorize_fixture_call(runtime.calls[0], evidence)
            position = await f.until(saver, position, lambda _: len(runtime.executed) == 1)
            runtime.route = "paused"
            position = await f.until(saver, position, lambda item: item.tasks[-1].node == "recheck_after_wait")
            self.assertFalse(position.waits)
            self.assertEqual(runtime.prepare_calls, 2)
            original = runtime.receipt("unentered:wait:approval-request:call-two")
            self.assertIsNotNone(original)
            self.assertEqual(original["outcome"], "withdrawn_unentered")
            self.assertIsNone(runtime.receipt("consumed:wait:approval-request:call-two"))
            self.assertIsNone(runtime.receipt("approved:call-two"))
            await self.assert_bad_control_marker_refused(runtime.driver, position)
            saved = await f.rows(saver)
        async with open_checkpoint_store(f.path) as saver:
            driver = self.base.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await f.stop(driver)
            await self.assert_boundary(driver, position)
            self.assertEqual(await f.rows(saver), saved)
            position = await f.advance(saver, position)
            self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
            self.assertEqual(runtime.executed, ["call-one"])
            runtime.route = "input_sync"
            position = await f.until(saver, position, lambda item: item.next_nodes == ("input_sync",))
            self.assertEqual(runtime.executed, ["call-one"])
            self.assertEqual(runtime.receipt("call-two")["evidence_ref"], "not-executed-call-two")
            self.assertEqual(runtime.receipt("unentered:wait:approval-request:call-two"), original)
            self.assertIsNone(runtime.receipt("approved:call-two"))
            self.assertEqual((len(runtime.attempts), len(runtime.fallback_attempts), runtime.adoption_calls), (2, 1, 0))

    async def test_later_withdrawal_at_entry_preserves_old_consumption_without_reusing_it(self):
        await self.withdrawn_second_approval("recheck")

    async def test_later_withdrawal_before_interrupt_preserves_old_consumption_without_reusing_it(self):
        await self.withdrawn_second_approval("inspect")


if __name__ == "__main__":
    unittest.main()
