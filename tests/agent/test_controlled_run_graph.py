"""Real saver composition; fixture receipts do not authorize production retries."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import unittest

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.run_graph import (
    RunGraphError, compile_controlled_run_graph, compile_retry_resolution_run_graph,
    compile_run_graph, compile_tool_control_run_graph,
)
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.controlled_run import (
    CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_PROTOCOL, CONTROLLED_RUN_STATE_VERSION,
)
from devflow.runtime.ports.agent import ModelGraphError, ModelOutcome
from devflow.runtime.ports.graph import GraphIdentity, ResumeIntent
from devflow.runtime.ports.model_retry_resolution import (
    ModelRetryResolution, RETRY_RESOLUTION_GRAPH_VERSION, RETRY_RESOLUTION_STATE_VERSION,
)
from devflow.runtime.ports.tool_control import TOOL_CONTROL_GRAPH_VERSION, TOOL_CONTROL_STATE_VERSION
from tests.agent.test_retry_resolution import decode_resolution
from tests.agent.test_run_graph import AgentRuntimeFixture
from tests.agent.test_tool_interrupt_boundary import SeparateApprovalRuntime


class RetryChoiceRuntime(AgentRuntimeFixture):
    def __init__(self, path):
        super().__init__(path)
        self.disposition = "wait"
        self.model_calls = []
        self.resolutions = []
        self.legacy_checks = 0

    async def request_model_once(self, identity, step):
        self.model_calls.append(step)
        if not self.db.execute("SELECT 1 FROM receipts WHERE key='first-attempt'").fetchone():
            outcome = ModelOutcome(step.model_step_id, "retry_wait", "original-attempt",
                retry_ref="original-retry", error_code="MODEL_RATE_LIMITED")
            self.put("first-attempt", asdict(outcome))
            return outcome
        return await super().request_model_once(identity, step)

    async def resolve_model_retry(self, identity, step, outcome):
        resolution = ModelRetryResolution(identity, step, outcome, self.disposition,
                                           "resolution-" + self.disposition)
        self.put(resolution.decision_ref, asdict(resolution))
        self.resolutions.append(resolution)
        return resolution

    async def model_retry_ready(self, *args):
        self.legacy_checks += 1
        raise AssertionError("Combined graph cannot use the legacy boolean gate")


class ControlledRuntime(SeparateApprovalRuntime, RetryChoiceRuntime):
    async def after_wait(self, *args):
        await super().after_wait(*args)
        return self.route


class ControlledRunGraphTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "checkpoints.sqlite3"
        self.runtime = ControlledRuntime(self.root / "receipts.sqlite3")
        self.addCleanup(self.runtime.close)
        self.identity = GraphIdentity("run-1", "thread-1", 1,
            CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def initial(self):
        return {"identity": asdict(self.identity), "trigger_ref": "initial-snapshot",
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}

    def driver(self, saver, runtime=None):
        runtime = runtime or self.runtime
        return DurableGraphAdapter(compile_controlled_run_graph(runtime, saver,
            retry_resolver=runtime, max_tool_calls=4), saver, self.identity)

    async def stop(self, driver):
        proof = await driver.stop_and_drain(timeout=5)
        self.assertTrue(proof.driver_stopped and proof.writers_stopped)
        self.assertEqual(proof.pending_writes, 0)

    async def start(self, saver, runtime=None):
        driver = self.driver(saver, runtime)
        try:
            return await driver.start(self.initial())
        finally:
            await self.stop(driver)

    async def advance(self, saver, position, runtime=None):
        driver = self.driver(saver, runtime)
        try:
            result = await driver.advance(position)
        finally:
            await self.stop(driver)
        if not result.waits:
            facts = await driver.inspect_stopped_boundary(result)
            self.assertEqual(facts.position, result)
        return result

    async def until(self, saver, position, predicate, runtime=None, limit=30):
        for _ in range(limit):
            if predicate(position):
                return position
            position = await self.advance(saver, position, runtime)
        self.fail("Combined candidate did not reach its expected bounded position")

    async def rows(self, saver):
        rows = []
        for table in ("checkpoints", "writes"):
            rows.append(tuple(await saver.conn.execute_fetchall(f"SELECT * FROM {table} ORDER BY rowid")))
        return tuple(rows)

    async def test_original_retry_reopens_then_each_approval_retains_its_own_group_gate(self):
        runtime = self.runtime
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver),
                lambda value: value.tasks[-1].node == "retry_gate")
            original_step = runtime.model_calls[0]
            position = await self.advance(saver, position)
            self.assertEqual(position.tasks[-1].node, "retry_gate")
            self.assertEqual(runtime.resolutions[-1].disposition, "wait")
            self.assertEqual(runtime.model_requests, [])
            saved = await self.rows(saver)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await self.stop(driver)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.model_retry.step, original_step)
            self.assertEqual(facts.model_retry.outcome, runtime.resolutions[-1].original_outcome)
            self.assertEqual(await self.rows(saver), saved)
            runtime.disposition = "ready"
            position = await self.advance(saver, position)
            self.assertEqual(position.tasks[-1].node, "request_once")
            self.assertEqual(runtime.model_calls, [original_step])
            position = await self.advance(saver, position)
            self.assertEqual(runtime.model_calls, [original_step, original_step])
            self.assertEqual(runtime.legacy_checks, 0)
            position = await self.until(saver, position, lambda value: bool(value.waits))
            self.assertEqual(runtime.model_requests, ["planner", "actor"])
            values = (await self.driver(saver).graph.aget_state({"configurable": {
                "thread_id": self.identity.graph_thread_id}})).values
            self.assertIsNone(values["model_retry_resolution"])
            self.assertEqual(values["controlled_run_protocol"], CONTROLLED_RUN_PROTOCOL)

        bindings = []
        original_model_calls = tuple(runtime.model_calls)
        for index, call_id in enumerate(runtime.calls):
            async with open_checkpoint_store(self.path) as saver:
                position = await self.until(saver, position, lambda value: bool(value.waits))
                target = position.waits[0]
                self.assertNotIn(target.binding, bindings)
                bindings.append(target.binding)
                self.assertEqual(runtime.executed, list(runtime.calls[:index]))
                driver = self.driver(saver)
                try:
                    position = await driver.resume(position, ResumeIntent(
                        "intent:" + call_id, target, "decision", "decision:" + call_id))
                finally:
                    await self.stop(driver)
                evidence = await driver.inspect_wait(target.binding)
                runtime.confirm(evidence)
                runtime.authorize_fixture_call(call_id, evidence)
                runtime.route = "paused"
                position = await self.advance(saver, position)
                self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
                saved = await self.rows(saver)
            async with open_checkpoint_store(self.path) as saver:
                driver = self.driver(saver)
                self.assertEqual(await driver.inspect(), position)
                await self.stop(driver)
                await driver.inspect_stopped_boundary(position)
                self.assertEqual(await self.rows(saver), saved)
                position = await self.advance(saver, position)
                self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
                self.assertEqual(runtime.executed, list(runtime.calls[:index]))
                runtime.route = "proceed"
                position = await self.until(saver, position,
                    lambda _: len(runtime.executed) == index + 1)
                self.assertEqual(tuple(runtime.model_calls), original_model_calls)
                self.assertEqual(runtime.receipt("consumed:" + target.binding.wait_id), "intent:" + call_id)
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, position, lambda value: value.next_nodes == ("input_sync",))
            self.assertEqual(runtime.executed, list(runtime.calls))
            self.assertEqual(tuple(runtime.model_calls), original_model_calls)
            self.assertEqual(runtime.legacy_checks, 0)
            self.assertEqual([item.disposition for item in runtime.resolutions], ["wait", "ready"])

    async def test_superseded_retry_returns_to_input_sync_without_a_tool_or_plan(self):
        self.runtime.disposition = "superseded"
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver),
                lambda value: value.tasks[-1].node == "retry_gate")
            position = await self.advance(saver, position)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await self.stop(driver)
            position = await self.until(saver, position, lambda value: value.next_nodes == ("input_sync",))
            values = (await driver.graph.aget_state(driver.config)).values
            resolution = decode_resolution(values["model_retry_resolution"])
            self.assertEqual(resolution, self.runtime.resolutions[0])
            self.assertEqual(values["model_outcome"]["kind"], "stale")
            self.assertEqual(values["model_outcome"]["attempt_id"], resolution.original_outcome.attempt_id)
            self.assertEqual(len(self.runtime.model_calls), 1)
            self.assertEqual(self.runtime.model_requests, [])
            self.assertEqual(self.runtime.executed, [])
            self.assertEqual(self.runtime.prepare_calls, 0)
            self.assertIsNone(self.runtime.receipt("plan"))

    async def test_unentered_approval_reopens_after_retry_and_closes_original_group(self):
        runtime = RetryChoiceRuntime(self.root / "unentered-receipts.sqlite3")
        self.addCleanup(runtime.close)
        runtime.disposition, runtime.route, runtime.withdrawn = "ready", "paused", True
        runtime.kinds["call-one"] = "approval"
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver, runtime),
                lambda value: value.tasks[-1].node == "recheck_after_wait", runtime)
            self.assertFalse(position.waits)
            self.assertEqual(runtime.model_requests, ["planner", "actor"])
            self.assertEqual(runtime.executed, [])
            receipt = runtime.db.execute("SELECT value FROM receipts WHERE key='unentered'").fetchone()
            self.assertIsNotNone(receipt)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver, runtime)
            self.assertEqual(await driver.inspect(), position)
            await self.stop(driver)
            before = await self.rows(saver)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.control_status, "not_control")
            self.assertEqual(await self.rows(saver), before)
            runtime.route = "input_sync"
            position = await self.until(saver, position,
                lambda value: value.next_nodes == ("input_sync",), runtime)
            self.assertEqual(runtime.executed, [])
            self.assertEqual(runtime.model_requests, ["planner", "actor"])
            self.assertEqual(runtime.db.execute("SELECT value FROM receipts WHERE key='unentered'").fetchone(), receipt)
            for call_id in runtime.calls:
                row = runtime.db.execute("SELECT value FROM receipts WHERE key=?", (call_id,)).fetchone()
                self.assertIn("not-executed-" + call_id, row[0])

    async def test_retry_resolution_from_another_input_is_rejected_before_dispatch(self):
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver),
                lambda value: value.tasks[-1].node == "retry_gate")
            resolve = self.runtime.resolve_model_retry

            async def wrong_input(*args):
                decision = await resolve(*args)
                return replace(decision, step=replace(decision.step, input_sha256="b" * 64))

            self.runtime.resolve_model_retry = wrong_input
            with self.assertRaisesRegex(ModelGraphError, "original binding"):
                await self.advance(saver, position)
            self.assertEqual(len(self.runtime.model_calls), 1)
            self.assertEqual(self.runtime.executed, [])
            self.assertEqual(self.runtime.prepare_calls, 0)

    async def test_compilers_and_persisted_marker_cannot_be_mixed(self):
        async with open_checkpoint_store(self.path) as saver:
            graphs = (
                compile_run_graph(self.runtime, saver, max_tool_calls=4),
                compile_retry_resolution_run_graph(self.runtime, saver, retry_resolver=self.runtime, max_tool_calls=4),
                compile_tool_control_run_graph(self.runtime, saver, max_tool_calls=4),
                compile_controlled_run_graph(self.runtime, saver, retry_resolver=self.runtime, max_tool_calls=4),
            )
            identities = (
                replace(self.identity, graph_version="legacy", state_schema_version=3),
                replace(self.identity, graph_version=RETRY_RESOLUTION_GRAPH_VERSION, state_schema_version=RETRY_RESOLUTION_STATE_VERSION),
                replace(self.identity, graph_version=TOOL_CONTROL_GRAPH_VERSION, state_schema_version=TOOL_CONTROL_STATE_VERSION),
                self.identity,
            )
            before = await self.rows(saver)
            for graph_index, graph in enumerate(graphs):
                for identity_index, identity in enumerate(identities):
                    with self.subTest(graph=graph_index, identity=identity_index):
                        if graph_index == identity_index:
                            DurableGraphAdapter(graph, saver, identity)
                        else:
                            with self.assertRaises(GraphConflict):
                                DurableGraphAdapter(graph, saver, identity)
            with self.assertRaises(GraphConflict):
                DurableGraphAdapter(graphs[-1], saver, replace(self.identity, state_schema_version=4))
            with self.assertRaises(RunGraphError):
                compile_controlled_run_graph(self.runtime, saver, retry_resolver=object(), max_tool_calls=4)
            self.assertEqual(await self.rows(saver), before)
            position = await self.start(saver)
            driver = self.driver(saver)
            record = await saver.aget_tuple(driver.config)
            for marker in (None, "foreign.v1"):
                changed = deepcopy(record.checkpoint)
                if marker is None:
                    del changed["channel_values"]["controlled_run_protocol"]
                else:
                    changed["channel_values"]["controlled_run_protocol"] = marker
                await saver.aput(record.parent_config, changed, record.metadata, {})
                with self.assertRaisesRegex(GraphConflict, "original protocol marker"):
                    await driver.inspect()
                await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            self.assertEqual(await driver.inspect(), position)
            await self.stop(driver)
            self.assertEqual(self.runtime.model_calls, [])


if __name__ == "__main__":
    unittest.main()
