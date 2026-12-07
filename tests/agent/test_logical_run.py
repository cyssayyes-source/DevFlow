"""Actual saver candidate; fixture receipts are not A's production loop ledger."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.logical_model import preparation
from devflow.agent.logical_run import compile_logical_run_graph
from devflow.agent.model_loop_limit import StoppedModelLoopReader
from devflow.agent.run_graph import compile_controlled_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.agent import ModelGraphError, ModelOutcome
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition, ResumeIntent
from devflow.runtime.ports.logical_model import (
    LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION, LOGICAL_RUN_PROTOCOL,
    ModelLoopLimit, PreparedLogicalModel,
)
from devflow.runtime.ports.model_retry_resolution import ModelRetryResolution
from tests.agent.test_run_graph import AgentRuntimeFixture
from tests.agent.test_tool_interrupt_boundary import SeparateApprovalRuntime


class LogicalRuntime(AgentRuntimeFixture):
    def __init__(self, path, maximum=5):
        super().__init__(path)
        self.maximum = maximum
        self.preparations = []
        self.attempts = []
        self.retry = False
        self.retry_disposition = "wait"
        self.checkpoints = False

    async def prepare_logical_model_step(self, identity, request):
        key = "logical:" + request.request_id
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        if row:
            return preparation(json.loads(row[0]))
        count = self.db.execute("SELECT count(*) FROM receipts WHERE key LIKE 'logical:%'").fetchone()[0]
        if count >= self.maximum:
            result = ModelLoopLimit(identity, request, "limit:" + request.request_id,
                                    "c" * 64, self.maximum, self.maximum)
        else:
            step = await super().prepare_model_step(identity, request)
            result = PreparedLogicalModel(identity, request, step, "prepared:" + request.request_id,
                                           "c" * 64, count + 1, self.maximum)
        self.put(key, asdict(result))
        self.preparations.append(result)
        return result

    async def prepare_model_step(self, *args):
        raise AssertionError("Legacy preparation used")

    async def loop_snapshot(self, *args):
        raise AssertionError("Legacy cumulative policy used")

    async def persist_loop_update(self, *args):
        raise AssertionError("Legacy counter used")

    async def question_comparison_digest(self, *args):
        raise AssertionError("Legacy repeated-question gate used")

    async def request_model_once(self, identity, step):
        if self.checkpoints:
            await self.driver.verify_prepared_step(identity, step)
        self.attempts.append(step)
        if self.retry:
            return ModelOutcome(step.model_step_id, "retry_wait", "attempt-" + str(len(self.attempts)),
                                retry_ref="retry-" + str(len(self.attempts)), error_code="MODEL_RATE_LIMITED")
        return await super().request_model_once(identity, step)

    async def resolve_model_retry(self, identity, step, outcome):
        if self.checkpoints:
            await self.driver.verify_model_retry(identity, step, outcome)
        return ModelRetryResolution(identity, step, outcome, self.retry_disposition,
                                    "resolution-" + outcome.attempt_id + self.retry_disposition)


class ApprovalLogicalRuntime(SeparateApprovalRuntime, LogicalRuntime):
    async def after_wait(self, *args):
        await super().after_wait(*args)
        return self.route


class LogicalRunTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "checkpoints.sqlite3"
        self.runtime = LogicalRuntime(self.root / "receipts.sqlite3")
        self.addCleanup(self.runtime.close)
        self.identity = GraphIdentity("run-1", "thread-1", 1, LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def driver(self, saver):
        driver = DurableGraphAdapter(compile_logical_run_graph(self.runtime, saver,
            logical_runtime=self.runtime, retry_resolver=self.runtime, max_tool_calls=4), saver, self.identity)
        self.runtime.driver = driver
        return driver

    async def stop(self, driver):
        evidence = await driver.stop_and_drain(timeout=5)
        self.assertTrue(evidence.driver_stopped and evidence.writers_stopped)

    async def start(self, saver):
        driver = self.driver(saver)
        try:
            return await driver.start({"identity": asdict(self.identity), "trigger_ref": "initial-snapshot",
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
        finally:
            await self.stop(driver)

    async def advance(self, saver, position):
        driver = self.driver(saver)
        try:
            return await driver.advance(position)
        finally:
            await self.stop(driver)

    async def until(self, saver, position, predicate, limit=80):
        for _ in range(limit):
            if predicate(position):
                return position
            position = await self.advance(saver, position)
        self.fail("Candidate did not reach expected boundary")

    async def rows(self, saver):
        rows = []
        for table in ("checkpoints", "writes"):
            rows.append(tuple(await saver.conn.execute_fetchall(f"SELECT * FROM {table} ORDER BY rowid")))
        return tuple(rows)

    async def test_limit_clears_previous_result_and_gate_has_no_effects(self):
        self.runtime.maximum = 1
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver),
                                       lambda value: value.next_nodes == ("loop_limit_gate",))
            driver = self.runtime.driver
            values = (await driver.graph.aget_state(driver.config)).values
            self.assertIsNone(values["model_step"])
            self.assertIsNone(values["model_outcome"])
            self.assertIsNone(values["model_retry_resolution"])
            self.assertIsNone(values["completion"])
            self.assertEqual(values["logical_loop_protocol"], LOGICAL_RUN_PROTOCOL)
            self.assertEqual(self.runtime.model_requests, ["planner"])
            self.assertEqual(self.runtime.executed, [])
            self.assertIsInstance(preparation(values["logical_model_preparation"]), ModelLoopLimit)
            proof = await StoppedModelLoopReader(driver).inspect_model_loop_limit(position)
            self.assertEqual(proof.limit, preparation(values["logical_model_preparation"]))
            before = tuple(self.runtime.db.execute("SELECT * FROM receipts ORDER BY key"))
            for _ in range(2):
                position = await self.advance(saver, position)
                self.assertEqual(position.next_nodes, ("loop_limit_gate",))
                await StoppedModelLoopReader(self.runtime.driver).inspect_model_loop_limit(position)
            self.assertEqual(tuple(self.runtime.db.execute("SELECT * FROM receipts ORDER BY key")), before)
            self.assertEqual(len(self.runtime.attempts), 1)

    async def test_last_admitted_report_reaches_completion_without_legacy_limits(self):
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver),
                                       lambda value: value.kind == "completion_candidate")
            self.assertEqual(self.runtime.model_requests, ["planner", "actor", "actor", "evaluator", "reporter"])
            self.assertEqual([item.ordinal for item in self.runtime.preparations], [1, 2, 3, 4, 5])
            self.assertEqual(self.runtime.staged, 1)
            await self.runtime.driver.verify_completion_candidate(position, "completion-one")

    async def test_retry_reopen_keeps_original_ordinal_and_active_proofs(self):
        self.runtime.maximum = 1
        self.runtime.retry = self.runtime.checkpoints = True
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver), lambda value: value.tasks[-1].node == "retry_gate")
            position = await self.advance(saver, position)
            self.assertEqual(len(self.runtime.attempts), 1)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            await self.stop(driver)
            for _ in range(3):
                self.runtime.retry_disposition = "ready"
                position = await self.until(saver, await self.advance(saver, position),
                                           lambda value: value.tasks[-1].node == "retry_gate")
            self.assertEqual(len(self.runtime.preparations), 1)
            self.assertEqual(len(self.runtime.attempts), 4)
            self.assertEqual(len(set(self.runtime.attempts)), 1)
            self.runtime.retry_disposition = "superseded"
            position = await self.until(saver, await self.advance(saver, position),
                                       lambda value: value.next_nodes == ("input_sync",))
            self.assertEqual(len(self.runtime.preparations), 1)
            self.assertEqual(self.runtime.model_requests, [])

    async def test_committed_preparation_replays_after_process_kill_without_new_ordinal(self):
        self.runtime.maximum = 1
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver), lambda value: value.next_nodes == ("prepare_role",))
            self.assertEqual(self.runtime.preparations, [])
        process = subprocess.Popen([sys.executable, "-m", "tests.agent.test_logical_run", "prepare-worker",
            str(self.root), encode_graph_document(position).decode()], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True)
        try:
            line = await asyncio.wait_for(asyncio.to_thread(process.stdout.readline), 45)
            self.assertTrue(line, "Child stopped before its original preparation receipt committed: "
                            + (process.stderr.read() if not line else ""))
            original = preparation(json.loads(line))
            self.assertIsInstance(original, PreparedLogicalModel)
            self.assertEqual(original.ordinal, 1)
            self.assertIsNone(process.poll())
        finally:
            if process.poll() is None:
                process.kill()
            await asyncio.to_thread(process.wait, 15)
            process.stdout.close()
            process.stderr.close()
        self.assertNotEqual(process.returncode, 0)
        before = tuple(self.runtime.db.execute("SELECT * FROM receipts WHERE key LIKE 'logical:%'"))
        self.assertEqual(len(before), 1)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            position = await driver.inspect()
            self.assertEqual(position.next_nodes, ("model",))
            self.assertEqual(position.tasks[-1].node, "prepare_model_step")
            await self.stop(driver)
            position = await self.until(saver, position, lambda value: value.tasks[-1].node == "request_once")
            driver = self.runtime.driver
            snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
            self.assertEqual(preparation(snapshot.tasks[0].state.values["logical_model_preparation"]), original)
            self.assertEqual(tuple(self.runtime.db.execute("SELECT * FROM receipts WHERE key LIKE 'logical:%'")), before)
            self.assertEqual(self.runtime.preparations, [])
            self.assertEqual(self.runtime.attempts, [])

    async def test_final_admitted_question_uses_no_legacy_repetition_gate(self):
        self.runtime.maximum = 2
        self.runtime.actor_decision = "question"
        self.runtime.binding = replace(self.runtime.binding, kind="question")
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver), lambda value: bool(value.waits))
            self.assertEqual(position.waits[0].binding.kind, "question")
            self.assertEqual(self.runtime.model_requests, ["planner", "actor"])
            self.assertEqual([item.ordinal for item in self.runtime.preparations], [1, 2])

    async def test_candidate_version_and_return_binding_are_explicit(self):
        async with open_checkpoint_store(self.path) as saver:
            graph = self.driver(saver).graph
            for identity in (replace(self.identity, state_schema_version=5),
                             replace(self.identity, graph_version="devflow-run-graph-controlled-v1", state_schema_version=5)):
                with self.assertRaises(GraphConflict):
                    DurableGraphAdapter(graph, saver, identity)
            old = compile_controlled_run_graph(self.runtime, saver, retry_resolver=self.runtime, max_tool_calls=4)
            with self.assertRaises(GraphConflict):
                DurableGraphAdapter(old, saver, self.identity)
            original = self.runtime.prepare_logical_model_step

            async def wrong_request(identity, request):
                result = await original(identity, request)
                return replace(result, request=replace(request, purpose_ref="foreign-purpose"))

            self.runtime.prepare_logical_model_step = wrong_request
            with self.assertRaises(ModelGraphError):
                await self.until(saver, await self.start(saver), lambda value: value.next_nodes == ("loop_limit_gate",))
            self.assertEqual(self.runtime.attempts, [])

    async def test_last_tool_round_retains_both_original_approvals_before_limit(self):
        runtime = self.runtime = ApprovalLogicalRuntime(self.root / "approvals.sqlite3")
        self.addCleanup(runtime.close)
        runtime.maximum = 2
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver), lambda value: bool(value.waits))
            for index, call in enumerate(runtime.calls):
                position = await self.until(saver, position, lambda value: bool(value.waits))
                target = position.waits[0]
                driver = self.driver(saver)
                try:
                    position = await driver.resume(position, ResumeIntent("intent:" + call, target, "decision", "decision:" + call))
                finally:
                    await self.stop(driver)
                evidence = await driver.inspect_wait(target.binding)
                runtime.confirm(evidence)
                runtime.authorize_fixture_call(call, evidence)
                runtime.route = "paused"
                position = await self.advance(saver, position)
                self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
                await self.runtime.driver.inspect_stopped_boundary(position)
                position = await self.advance(saver, position)
                self.assertEqual(position.tasks[-1].node, "recheck_after_wait")
                self.assertEqual(runtime.executed, list(runtime.calls[:index]))
                runtime.route = "proceed"
                position = await self.until(saver, position, lambda _: len(runtime.executed) == index + 1)
            position = await self.until(saver, position, lambda value: value.next_nodes == ("loop_limit_gate",))
            proof = await StoppedModelLoopReader(self.runtime.driver).inspect_model_loop_limit(position)
            self.assertEqual(proof.limit.consumed_loops, 2)
            self.assertEqual(runtime.executed, list(runtime.calls))
            self.assertEqual(runtime.model_requests, ["planner", "actor"])
            self.assertEqual(len(runtime.attempts), 2)

    async def test_reader_reopens_without_writes_and_rejects_changed_lineage(self):
        self.runtime.maximum = 1
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver), lambda value: value.next_nodes == ("loop_limit_gate",))
            before = await self.rows(saver)
        async with open_checkpoint_store(self.path) as saver:
            driver = self.driver(saver)
            reader = StoppedModelLoopReader(driver)
            with self.assertRaises(GraphConflict):
                await reader.inspect_model_loop_limit(position)
            self.assertEqual(await driver.inspect(), position)
            await self.stop(driver)
            proof = await reader.inspect_model_loop_limit(position)
            self.assertEqual(proof.limit, self.runtime.preparations[-1])
            self.assertEqual(await self.rows(saver), before)
            root = await saver.aget_tuple(driver.config)
            original_parent = await saver.aget_tuple(root.parent_config)
            source = await driver.graph.aget_state(root.parent_config, subgraphs=True)
            child = await saver.aget_tuple(source.tasks[0].state.config)
            cases = [
                (root, {"model_outcome": {"kind": "accepted"}}),
                (root, {"model_retry_ready": True}),
                (root, {"completion": "old-report"}),
                (root, {"logical_model_preparation": {**asdict(proof.limit), "decision_ref": "foreign-receipt"}}),
                (root, {"logical_model_preparation": {**asdict(proof.limit), "max_loops": True}}),
                (original_parent, {"model_request": {**asdict(proof.limit.request), "purpose_ref": "foreign-source"}}),
                (child, {"logical_model_preparation": {**asdict(proof.limit), "limits_ref": "d" * 64}}),
            ]
            for record, changes in cases:
                with self.subTest(changes=changes):
                    changed = deepcopy(record.checkpoint)
                    changed["channel_values"].update(changes)
                    await saver.aput(record.parent_config, changed, record.metadata, {})
                    try:
                        with self.assertRaises(GraphConflict):
                            await reader.inspect_model_loop_limit(position)
                    finally:
                        await saver.aput(record.parent_config, record.checkpoint, record.metadata, {})
            self.assertEqual(await reader.inspect_model_loop_limit(position), proof)
            await saver.aput_writes(root.config, [("__error__", "unresolved")], position.tasks[0].task_id)
            with self.assertRaises(GraphConflict):
                await reader.inspect_model_loop_limit(position)

    async def test_cancelled_reader_keeps_original_store_ownership_until_finished(self):
        self.runtime.maximum = 1
        async with open_checkpoint_store(self.path) as saver:
            position = await self.until(saver, await self.start(saver), lambda value: value.next_nodes == ("loop_limit_gate",))
            driver = self.runtime.driver
            original = saver.aget_tuple
            entered, release = asyncio.Event(), asyncio.Event()

            async def delayed(config):
                entered.set()
                await release.wait()
                return await original(config)

            saver.aget_tuple = delayed
            task = asyncio.create_task(StoppedModelLoopReader(driver).inspect_model_loop_limit(position))
            try:
                await asyncio.wait_for(entered.wait(), 5)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                proof = await driver.stop_and_drain(timeout=0)
                self.assertFalse(proof.driver_stopped)
                self.assertTrue(saver.driver_active(self.identity.graph_thread_id))
            finally:
                release.set()
                await self.stop(driver)
                saver.aget_tuple = original
            self.assertEqual((await StoppedModelLoopReader(driver).inspect_model_loop_limit(position)).position, position)


async def preparation_worker(root, encoded):
    position = decode_graph_document(encoded.encode(), expected_type=GraphPosition)
    runtime = LogicalRuntime(root / "receipts.sqlite3", maximum=1)
    original = runtime.prepare_logical_model_step

    async def block_after_commit(identity, request):
        result = await original(identity, request)
        print(json.dumps(asdict(result)), flush=True)
        await asyncio.Event().wait()
        return result

    runtime.prepare_logical_model_step = block_after_commit
    try:
        async with open_checkpoint_store(root / "checkpoints.sqlite3") as saver:
            driver = DurableGraphAdapter(compile_logical_run_graph(runtime, saver, logical_runtime=runtime,
                retry_resolver=runtime, max_tool_calls=4), saver, position.identity)
            await driver.advance(position)
    finally:
        runtime.close()


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "prepare-worker":
        asyncio.run(preparation_worker(Path(sys.argv[2]), sys.argv[3]))
    else:
        unittest.main()
