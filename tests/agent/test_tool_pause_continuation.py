"""Pause after approval must preserve the original incomplete tool group."""

import asyncio
from copy import deepcopy
from dataclasses import replace
import sqlite3
import unittest
from unittest.mock import patch

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.run_graph import compile_run_graph, compile_tool_control_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.agent import ToolCycleError
from devflow.runtime.ports.graph import ResumeIntent
from devflow.runtime.ports.tool_control import TOOL_CONTROL_GRAPH_VERSION, TOOL_CONTROL_STATE_VERSION
from tests.agent import test_human_control_boundary as fixtures
from tests.agent.test_run_graph import AgentRuntimeFixture
from tests.agent.test_tool_interrupt_boundary import SeparateApprovalRuntime


class PausingSeparateRuntime(SeparateApprovalRuntime, AgentRuntimeFixture):
    async def after_wait(self, identity, request, consumption, entry):
        await super().after_wait(identity, request, consumption, entry)
        return self.route


class ToolPauseContinuationTests(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.HumanControlBoundaryTests.setUp
    runtime = fixtures.HumanControlBoundaryTests.runtime
    initial = fixtures.HumanControlBoundaryTests.initial
    rows = fixtures.HumanControlBoundaryTests.rows
    rewrite_writes = fixtures.HumanControlBoundaryTests.rewrite_writes

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        self.identity = replace(self.identity, graph_version=TOOL_CONTROL_GRAPH_VERSION,
                                state_schema_version=TOOL_CONTROL_STATE_VERSION)

    def driver(self, runtime, saver):
        return DurableGraphAdapter(compile_tool_control_run_graph(runtime, saver, max_tool_calls=4), saver, self.identity)

    async def paused(self, runtime, saver, *, withdrawn=False):
        runtime.kinds["call-one"] = "approval"
        runtime.route, runtime.withdrawn = "paused", withdrawn
        driver = self.driver(runtime, saver)
        position = await driver.start(self.initial())
        for _ in range(40):
            if position.waits:
                position = await driver.resume(position, ResumeIntent(
                    "decision-one", position.waits[0], "decision", "decision-ref"))
                runtime.confirm(await driver.inspect_wait(runtime.binding))
                runtime.approved = True
            else:
                position = await driver.advance(position)
            if position.tasks[-1].node == "recheck_after_wait":
                await driver.stop_and_drain(timeout=5)
                await driver.inspect_stopped_boundary(position)
                self.assertEqual(runtime.model_requests, ["planner", "actor"])
                self.assertEqual(runtime.executed, [])
                return driver, position
        self.fail("Original approval did not reach its retained control gate")

    async def advance(self, runtime, saver, position):
        driver = self.driver(runtime, saver)
        result = await driver.advance(position)
        await driver.stop_and_drain(timeout=5)
        if not result.waits:
            await driver.inspect_stopped_boundary(result)
        return driver, result

    async def test_pause_return_resumes_original_group_before_another_model(self):
        runtime = self.runtime()
        path = self.root / "approval-pause.sqlite3"
        async with open_checkpoint_store(path) as saver:
            driver, position = await self.paused(runtime, saver)
            for _ in range(2):
                driver, position = await self.advance(runtime, saver, position)
                self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
                self.assertEqual(runtime.executed, [])
            self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.control_status, "not_control")
            requests = tuple(runtime.model_requests)
            receipt = runtime.db.execute("SELECT value FROM receipts WHERE key='consumed'").fetchone()
            before = await self.rows(saver)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            self.assertEqual(await self.rows(saver), before)
        async with open_checkpoint_store(path) as saver:
            driver = self.driver(runtime, saver)
            self.assertEqual(await driver.inspect(), position)
            await driver.stop_and_drain(timeout=5)
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            self.assertEqual(await self.rows(saver), before)
            runtime.route = "proceed"
            for _ in range(12):
                driver, position = await self.advance(runtime, saver, position)
                self.assertEqual(tuple(runtime.model_requests), requests,
                    "Continue requested a new model before closing the original tool group")
                if runtime.executed == ["call-one", "call-two"]:
                    break
            self.assertEqual(runtime.executed, ["call-one", "call-two"])
            self.assertEqual(runtime.db.execute("SELECT value FROM receipts WHERE key='consumed'").fetchone(), receipt)

    async def test_pending_input_closes_original_group_for_entered_and_unentered_waits(self):
        for withdrawn in (False, True):
            with self.subTest(withdrawn=withdrawn):
                runtime = AgentRuntimeFixture(self.root / f"input-{withdrawn}-ledger.sqlite3")
                self.addCleanup(runtime.close)
                async with open_checkpoint_store(self.root / f"input-{withdrawn}.sqlite3") as saver:
                    driver, position = await self.paused(runtime, saver, withdrawn=withdrawn)
                    runtime.route = "input_sync"
                    for _ in range(8):
                        driver, position = await self.advance(runtime, saver, position)
                        if position.next_nodes == ("input_sync",):
                            break
                    self.assertEqual(position.next_nodes, ("input_sync",))
                    self.assertEqual(runtime.model_requests, ["planner", "actor"])
                    self.assertEqual(runtime.executed, [])
                    self.assertEqual((await driver.graph.aget_state(driver.config)).values["tool_cycle_result"], "needs_sync")
                    for call in runtime.calls:
                        row = runtime.db.execute("SELECT value FROM receipts WHERE key=?", (call,)).fetchone()
                        self.assertIn("not-executed-" + call, row[0])

    async def test_stopping_recovery_and_source_fault_do_not_escape_original_group(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "stopping.sqlite3") as saver:
            driver, position = await self.paused(runtime, saver)
            for route in ("stopping", "recovery_required", "paused"):
                runtime.route = route
                driver, position = await self.advance(runtime, saver, position)
                self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
                self.assertEqual(runtime.model_requests, ["planner", "actor"])
                self.assertEqual(runtime.executed, [])
            original = runtime.after_wait

            async def failed(*args):
                await original(*args)
                runtime.db.execute("SELECT * FROM missing_original_approval_table")

            runtime.after_wait = failed
            driver = self.driver(runtime, saver)
            with self.assertRaisesRegex(sqlite3.OperationalError, "missing_original_approval_table"):
                await driver.advance(position)
            await driver.stop_and_drain(timeout=5)
            self.assertEqual(runtime.model_requests, ["planner", "actor"])
            self.assertEqual(runtime.executed, [])

    async def test_continue_rechecks_original_call_denial_and_staleness(self):
        for kind in ("denied", "stale"):
            with self.subTest(kind=kind):
                runtime = AgentRuntimeFixture(self.root / (kind + "-ledger.sqlite3"))
                self.addCleanup(runtime.close)
                async with open_checkpoint_store(self.root / (kind + ".sqlite3")) as saver:
                    driver, position = await self.paused(runtime, saver)
                    runtime.kinds["call-one"], runtime.route = kind, "proceed"
                    for _ in range(12):
                        driver, position = await self.advance(runtime, saver, position)
                        self.assertEqual(runtime.model_requests, ["planner", "actor"])
                        if (position.next_nodes == ("input_sync",) or
                                position.tasks[-1].node == "verify_message_group"):
                            break
                    else:
                        self.fail("Original group did not close after fresh call inspection")
                    self.assertEqual(runtime.executed, ["call-two"] if kind == "denied" else [])
                    row = runtime.db.execute("SELECT value FROM receipts WHERE key='call-one'").fetchone()
                    self.assertIn("denied-call-one" if kind == "denied" else "not-executed-call-one", row[0])

    async def test_invalid_control_result_cannot_dispatch_or_replace_original_group(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "invalid-route.sqlite3") as saver:
            driver, position = await self.paused(runtime, saver)
            runtime.route = "unknown-route"
            driver = self.driver(runtime, saver)
            with self.assertRaisesRegex(ToolCycleError, "Invalid retained approval control route"):
                await driver.advance(position)
            self.assertTrue((await driver.stop_and_drain(timeout=5)).writers_stopped)
            self.assertEqual(runtime.executed, [])
            self.assertEqual(runtime.model_requests, ["planner", "actor"])

    async def test_each_approval_keeps_its_own_gate_and_receipt(self):
        runtime = PausingSeparateRuntime(self.root / "separate-ledger.sqlite3")
        self.addCleanup(runtime.close)
        async with open_checkpoint_store(self.root / "separate.sqlite3") as saver:
            driver = self.driver(runtime, saver)
            position = await driver.start(self.initial())
            await driver.stop_and_drain(timeout=5)
            bindings = []
            for index, call_id in enumerate(runtime.calls):
                for _ in range(30):
                    if position.waits:
                        break
                    driver, position = await self.advance(runtime, saver, position)
                else:
                    self.fail("Original call did not reach its distinct approval")
                target = position.waits[0]
                self.assertNotIn(target.binding, bindings)
                bindings.append(target.binding)
                self.assertEqual(runtime.executed, list(runtime.calls[:index]))
                driver = self.driver(runtime, saver)
                position = await driver.resume(position, ResumeIntent(
                    "intent:" + call_id, target, "decision", "decision:" + call_id))
                await driver.stop_and_drain(timeout=5)
                evidence = await driver.inspect_wait(target.binding)
                runtime.confirm(evidence)
                runtime.authorize_fixture_call(call_id, evidence)
                runtime.route = "paused"
                driver, position = await self.advance(runtime, saver, position)
                self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
                driver, position = await self.advance(runtime, saver, position)
                self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
                self.assertEqual(runtime.executed, list(runtime.calls[:index]))
                self.assertEqual(runtime.model_requests, ["planner", "actor"])
                runtime.route = "proceed"
            for _ in range(8):
                driver, position = await self.advance(runtime, saver, position)
                if runtime.executed == list(runtime.calls):
                    break
            self.assertEqual(runtime.executed, list(runtime.calls))
            self.assertEqual(runtime.model_requests, ["planner", "actor"])
            for call_id, binding in zip(runtime.calls, bindings):
                self.assertEqual(runtime.receipt("consumed:" + binding.wait_id), "intent:" + call_id)

    async def test_unentered_gate_requires_original_settlement_and_compatible_engine(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "unentered.sqlite3") as saver:
            driver, position = await self.paused(runtime, saver, withdrawn=True)
            driver, position = await self.advance(runtime, saver, position)
            facts = await driver.inspect_stopped_boundary(position)
            root = await driver.graph.aget_state(driver.config, subgraphs=True)
            current = await saver.aget_tuple(root.tasks[0].state.config)
            prior = await saver.aget_tuple(current.parent_config)
            approval = await saver.aget_tuple(prior.parent_config)
            snapshot = await driver.graph.aget_state(approval.config, subgraphs=True)
            child = await saver.aget_tuple(snapshot.tasks[0].state.config)
            post = await saver.aget_tuple(child.parent_config)
            settlement = await saver.aget_tuple(post.parent_config)
            recheck = await saver.aget_tuple(settlement.parent_config)
            for record in (prior, approval, post, settlement, recheck):
                for index in range(len(record.pending_writes)):
                    await self.rewrite_writes(saver, record,
                        record.pending_writes[:index] + record.pending_writes[index + 1:])
                    with self.assertRaises(GraphConflict):
                        await driver.inspect_stopped_boundary(position)
                    await self.rewrite_writes(saver, record, record.pending_writes)
            with patch("devflow.agent.tool_interrupt_history.version", return_value="unverified"):
                with self.assertRaisesRegex(GraphConflict, "verified graph engine"):
                    await driver.inspect_stopped_boundary(position)
            await self.rewrite_writes(saver, current, current.pending_writes)
            await saver.aput_writes(current.config, [("__resume__", [{"intent_id": "foreign"}])], "foreign-task")
            with self.assertRaises(GraphConflict):
                await driver.inspect_stopped_boundary(position)
            await self.rewrite_writes(saver, current, [])
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            self.assertEqual(runtime.executed, [])

    async def test_retained_history_requires_original_resume_and_each_control_write(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "history.sqlite3") as saver:
            driver, position = await self.paused(runtime, saver)
            driver, position = await self.advance(runtime, saver, position)
            root = await driver.graph.aget_state(driver.config, subgraphs=True)
            current = await saver.aget_tuple(root.tasks[0].state.config)
            prior = await saver.aget_tuple(current.parent_config)
            approval = await saver.aget_tuple(prior.parent_config)
            snapshot = await driver.graph.aget_state(approval.config, subgraphs=True)
            child = await saver.aget_tuple(snapshot.tasks[0].state.config)
            post = await saver.aget_tuple(child.parent_config)
            awaiting = await saver.aget_tuple(post.parent_config)
            facts = await driver.inspect_stopped_boundary(position)
            for record in (prior, approval, post, awaiting):
                for index in range(len(record.pending_writes)):
                    await self.rewrite_writes(saver, record,
                        record.pending_writes[:index] + record.pending_writes[index + 1:])
                    with self.assertRaises(GraphConflict):
                        await driver.inspect_stopped_boundary(position)
                    await self.rewrite_writes(saver, record, record.pending_writes)
            for mutate in (
                lambda cp: cp["channel_values"].update(tool_control_protocol="foreign"),
                lambda cp: cp["channel_values"].update(group_ref="foreign"),
                lambda cp: cp["channel_values"].update(wait_route="proceed"),
                lambda cp: cp["versions_seen"].update(unrelated={}),
            ):
                changed = deepcopy(current.checkpoint)
                mutate(changed)
                await saver.aput(current.parent_config, changed, current.metadata, {})
                with self.assertRaises(GraphConflict):
                    await driver.inspect_stopped_boundary(position)
                await saver.aput(current.parent_config, current.checkpoint, current.metadata, {})
            self.assertEqual(await driver.inspect_stopped_boundary(position), facts)
            self.assertEqual(runtime.executed, [])

    async def test_cancelled_waiter_retains_original_recheck_task(self):
        runtime = self.runtime()
        entered, release = asyncio.Event(), asyncio.Event()
        async with open_checkpoint_store(self.root / "cancelled.sqlite3") as saver:
            driver, position = await self.paused(runtime, saver)
            original = runtime.after_wait

            async def delayed(*args):
                entered.set()
                await release.wait()
                return await original(*args)

            runtime.after_wait = delayed
            driver = self.driver(runtime, saver)
            caller = asyncio.create_task(driver.advance(position))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                caller.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await caller
                self.assertFalse((await driver.stop_and_drain(timeout=0)).writers_stopped)
                with self.assertRaises(RuntimeError):
                    await self.driver(runtime, saver).inspect()
            finally:
                release.set()
                self.assertTrue((await driver.stop_and_drain(timeout=5)).writers_stopped)
                await asyncio.gather(caller, return_exceptions=True)
            restored = await driver.inspect()
            self.assertEqual(restored.tasks[-1].node, "recheck_after_wait")
            await driver.inspect_stopped_boundary(restored)
            self.assertEqual(runtime.executed, [])
            self.assertEqual(runtime.model_requests, ["planner", "actor"])

    async def test_candidate_requires_explicit_compiler_and_state_version(self):
        runtime = self.runtime()
        async with open_checkpoint_store(self.root / "versions.sqlite3") as saver:
            before = await self.rows(saver)
            legacy = compile_run_graph(runtime, saver, max_tool_calls=4)
            candidate = compile_tool_control_run_graph(runtime, saver, max_tool_calls=4)
            for graph, identity in (
                (legacy, self.identity),
                (candidate, replace(self.identity, graph_version="legacy")),
                (candidate, replace(self.identity, state_schema_version=3)),
            ):
                with self.assertRaisesRegex(GraphConflict, "Tool control compiler"):
                    DurableGraphAdapter(graph, saver, identity)
            self.assertEqual(await self.rows(saver), before)
            self.assertEqual(runtime.model_requests, [])
