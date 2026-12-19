"""Real saver and durable receipt fixtures, never real resource authority."""

import asyncio
from copy import deepcopy
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from langgraph.graph import START, StateGraph

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.graphs.resource_graph import ResourceState, compile_resource_graph, decode_decision, decode_result
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.runs.graph import GraphIdentity, GraphPosition, InputBatch
from devflow.agent.state.resource import (
    RESOURCE_GRAPH_PROTOCOL, RESOURCE_GRAPH_VERSION, RESOURCE_STATE_VERSION,
    ResourceBoundary, ResourceDecision, ResourceGraphError, ResourceOperation, ResourceOperationResult,
)
from tests.agent.test_human import LedgerRuntime
from tests.tools.test_harness import HarnessFixture


class ResourceRootState(ResourceState, total=False):
    input_cursor: dict[str, int]
    boundary_kind: str
    completion: str | None
    continuation_id: str


def compile_root(saver, runtime, maximum=3):
    child = compile_resource_graph(runtime, max_operations=maximum)

    async def resource(state):
        value = await child.ainvoke({key: state[key] for key in (
            "identity", "resource_boundary", "resource_protocol")})
        return {key: value.get(key) for key in ("resource_decision", "resource_result", "resource_route")}

    root = StateGraph(ResourceRootState)
    root.add_node("initialize", lambda _: {})
    root.add_node("resource", resource)
    root.add_node("input_sync", lambda _: {})
    root.add_edge(START, "initialize")
    root.add_edge("initialize", "resource")
    root.add_edge("resource", "input_sync")
    root.add_edge("input_sync", "input_sync")
    return root.compile(checkpointer=saver, interrupt_after=["initialize"], interrupt_before=["input_sync"])


class ResourceRuntime(LedgerRuntime):
    def __init__(self, path):
        super().__init__(path)
        self.material = HarnessFixture()
        self.disposition = "wait"
        self.result_status = "observed"
        self.decisions, self.physical = [], []
        self.change_decision = lambda value: value
        self.change_result = lambda value: value
        self.hold_after_result = False
        self.hold_after_decision = False

    def read(self, key):
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    async def inspect_resource(self, boundary, previous, position):
        if position.identity != boundary.identity:
            raise AssertionError("Foreign original dispatch")
        key = "decision:" + position.tasks[-1].checkpoint_id
        stored = self.read(key)
        if stored is not None:
            decision = decode_decision(stored)
        else:
            operation = None
            if self.disposition in {"query", "terminate"}:
                sequence = previous.operation.sequence + 1 if previous else 1
                invocation = deepcopy(self.material.invocation)
                arguments = {"operation": self.disposition, "resource_id": boundary.process["resource_id"]}
                args = self.material.artifacts.put(arguments)
                invocation.update(run_id=boundary.identity.run_id, execution_epoch=boundary.identity.execution_epoch,
                    workspace_id=boundary.process["workspace_id"], call_id="management_" + str(sequence),
                    arguments_ref=args, arguments_hash=args["sha256"])
                operation = ResourceOperation(boundary, sequence, "operation_" + str(sequence), self.disposition,
                    invocation, self.material.artifacts.put({"receipt": sequence}))
            settlement = self.material.artifacts.put({"fixture_settled": True}) if self.disposition == "settled" else None
            decision = ResourceDecision(boundary, self.material.artifacts.put({"decision": key}),
                                        self.disposition, operation, settlement)
            self.put(key, asdict(decision))
        self.decisions.append((position, previous, decision))
        if self.hold_after_decision:
            print("resource-decision-committed", flush=True)
            await asyncio.Event().wait()
        return self.change_decision(decision)

    async def execute_resource_once(self, operation, position):
        if position.identity != operation.boundary.identity or position.tasks[-1].node != "execute_resource_once":
            raise AssertionError("Management requires original operation position")
        key = "result:" + operation.operation_id
        stored = self.read(key)
        if stored is not None:
            result = decode_result(stored)
            if result.operation != operation:
                raise AssertionError("Original fixture operation changed")
        else:
            self.physical.append(operation.operation_id)
            self.put("dispatch:" + operation.operation_id, asdict(operation))
            result = ResourceOperationResult(operation, self.result_status,
                self.material.artifacts.put({"result": operation.operation_id, "status": self.result_status}))
            self.put(key, asdict(result))
        if self.hold_after_result:
            print("resource-result-committed", flush=True)
            await asyncio.Event().wait()
        return self.change_result(result)


async def worker(directory, encoded, status):
    root = Path(directory)
    position = decode_graph_document(encoded.encode(), expected_type=GraphPosition)
    runtime = ResourceRuntime(root / "ledger.db")
    if status == "decision":
        runtime.disposition, runtime.hold_after_decision = "query", True
    else:
        runtime.result_status, runtime.hold_after_result = status, True
    try:
        async with open_checkpoint_store(root / "graph.db") as saver:
            driver = DurableGraphAdapter(compile_root(saver, runtime), saver, position.identity)
            await driver.advance(position)
    finally:
        runtime.close()


class ResourceGraphTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.identity = GraphIdentity("run-1", "thread-1", 1, RESOURCE_GRAPH_VERSION, RESOURCE_STATE_VERSION)
        self.runtime = ResourceRuntime(self.root / "ledger.db")
        material = self.runtime.material
        self.boundary = ResourceBoundary(self.identity, {
            "resource_id": "resource_one", "run_id": self.identity.run_id, "workspace_id": "workspace_test",
            "execution_epoch": 1, "launch_call_id": "launch_one", "backend_id": "fixture_backend",
            "identity_ref": material.artifacts.put({"fixture_launch": True}),
        }, material.artifacts.put({"fixture_started": True}))

    def tearDown(self):
        self.runtime.close()
        self.directory.cleanup()

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def initial(self):
        return {"identity": asdict(self.identity), "resource_boundary": asdict(self.boundary),
                "resource_protocol": RESOURCE_GRAPH_PROTOCOL,
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}

    def driver(self, saver, maximum=3):
        return DurableGraphAdapter(compile_root(saver, self.runtime, maximum), saver, self.identity)

    async def park(self, driver):
        position = await driver.start(self.initial())
        position = await driver.advance(position)
        self.assertEqual(position.tasks[-1].node, "inspect_resource")
        self.assertEqual(self.runtime.decisions, [])
        self.assertEqual(self.runtime.physical, [])
        return position

    def reopen_runtime(self):
        self.runtime.close()
        self.runtime = ResourceRuntime(self.root / "ledger.db")

    async def test_wait_query_reopen_terminate_then_explicit_settlement(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.park(driver)
            for _ in range(2):
                position = await driver.advance(position)
                self.assertEqual(position.tasks[-1].node, "inspect_resource")
            self.assertEqual(self.runtime.physical, [])
            digest = hashlib.sha256(b'["input-one"]').hexdigest()
            batch = InputBatch("batch-one", 1, 0, 1, 1, 0, 1, ("input-one",), digest, "inputs-one")
            with self.assertRaisesRegex(GraphConflict, "input_sync"):
                await driver.apply_inputs(position, batch)
            self.runtime.disposition = "query"
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "execute_resource_once")
            self.assertEqual(self.runtime.physical, [])
            original = self.runtime.decisions[-1][2].operation
            await driver.stop_and_drain(timeout=2)
        self.reopen_runtime()
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "inspect_resource")
            self.assertEqual(self.runtime.physical, [original.operation_id])
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "inspect_resource")
            self.assertEqual(self.runtime.decisions[-1][1].operation, original)
            self.runtime.disposition = "terminate"
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "execute_resource_once")
            termination = self.runtime.decisions[-1][2].operation
            self.assertEqual(termination.sequence, 2)
            self.assertNotEqual(termination.invocation["call_id"], original.invocation["call_id"])
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "inspect_resource")
            self.runtime.disposition = "settled"
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "resource_settled")
            await driver.stop_and_drain(timeout=2)
        self.reopen_runtime()
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            position = await driver.advance(position)
            self.assertEqual(position.next_nodes, ("input_sync",))
            self.assertEqual(position.kind, "boundary")
            self.assertEqual(self.runtime.decisions, [])
            self.assertEqual(self.runtime.physical, [])
            values = (await driver.graph.aget_state(driver.config)).values
            self.assertEqual(values["resource_route"], "input_sync")
            self.assertEqual(values["resource_boundary"], asdict(self.boundary))
            self.assertEqual(values["input_cursor"], {"applied_input_seq": 0, "context_revision": 0})
            self.assertIsNone(values.get("completion"))
            self.assertEqual(self.runtime.db.execute("SELECT count(*) FROM receipts WHERE key LIKE 'dispatch:%'").fetchone()[0], 2)
            await driver.stop_and_drain(timeout=2)

    async def kill_worker(self, position, status):
        self.runtime.close()
        child = subprocess.Popen([sys.executable, "-m", __name__, str(self.root),
            encode_graph_document(position).decode(), status],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        reading = asyncio.create_task(asyncio.to_thread(child.stdout.readline))
        try:
            marker = await asyncio.wait_for(asyncio.shield(reading), 45)
            if not marker:
                await asyncio.to_thread(child.wait, 15)
                self.fail("Resource worker exited before result commit: " + await asyncio.to_thread(child.stderr.read))
            expected = "resource-decision-committed" if status == "decision" else "resource-result-committed"
            self.assertEqual(marker.strip(), expected)
            self.assertIsNone(child.poll())
        finally:
            if child.poll() is None:
                child.kill()
            await asyncio.to_thread(child.wait, 15)
            await reading
            child.stdout.close()
            child.stderr.close()
            self.runtime = ResourceRuntime(self.root / "ledger.db")
        self.assertNotEqual(child.returncode, 0)

    async def crash_case(self, status):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.park(driver)
            self.runtime.disposition = "query"
            position = await driver.advance(position)
            await driver.stop_and_drain(timeout=2)
        await self.kill_worker(position, status)
        before = self.runtime.db.execute("SELECT * FROM receipts ORDER BY key").fetchall()
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "resource_blocked" if status == "unknown" else "inspect_resource")
            self.assertEqual(self.runtime.physical, [])
            self.assertEqual(self.runtime.db.execute("SELECT * FROM receipts ORDER BY key").fetchall(), before)
            await driver.stop_and_drain(timeout=2)
        self.reopen_runtime()
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            self.runtime.disposition = "settled" if status == "unknown" else "wait"
            for _ in range(2):
                position = await driver.advance(position)
                self.assertEqual(position.tasks[-1].node, "resource_blocked" if status == "unknown" else "inspect_resource")
            self.assertEqual(self.runtime.physical, [])
            if status == "unknown":
                self.assertEqual(self.runtime.decisions, [])
                self.assertEqual(self.runtime.db.execute("SELECT * FROM receipts ORDER BY key").fetchall(), before)
            await driver.stop_and_drain(timeout=2)

    async def test_committed_observation_after_process_death_is_not_redispatched(self):
        await self.crash_case("observed")

    async def test_committed_decision_after_process_death_reuses_original_operation(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.park(driver)
            await driver.stop_and_drain(timeout=2)
        await self.kill_worker(position, "decision")
        before = self.runtime.db.execute("SELECT * FROM receipts ORDER BY key").fetchall()
        self.assertEqual(len(before), 1)
        original = decode_decision(json.loads(before[0][1]))
        self.runtime.disposition = "terminate"
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "execute_resource_once")
            self.assertEqual(self.runtime.decisions[-1][2], original)
            self.assertEqual(self.runtime.db.execute("SELECT * FROM receipts ORDER BY key").fetchall(), before)
            self.assertEqual(self.runtime.physical, [])
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "inspect_resource")
            self.assertEqual(self.runtime.physical, [original.operation.operation_id])
            self.assertEqual(self.runtime.read("dispatch:" + original.operation.operation_id)["operation"], "query")
            await driver.stop_and_drain(timeout=2)

    async def test_unknown_after_process_death_cannot_become_wait_or_settled(self):
        await self.crash_case("unknown")

    async def test_original_launch_may_settle_without_a_management_operation(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.park(driver)
            self.runtime.disposition = "settled"
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "resource_settled")
            decision = self.runtime.decisions[-1][2]
            self.assertIsNone(decision.operation)
            self.assertIsNotNone(decision.settlement_ref)
            position = await driver.advance(position)
            self.assertEqual(position.next_nodes, ("input_sync",))
            self.assertEqual(self.runtime.physical, [])
            values = (await driver.graph.aget_state(driver.config)).values
            self.assertIsNone(values.get("resource_result"))
            self.assertIsNone(values.get("completion"))
            self.assertEqual(values["input_cursor"], self.initial()["input_cursor"])
            await driver.stop_and_drain(timeout=2)

    async def test_runtime_failure_retains_original_operation_without_graph_retry(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.park(driver)
            self.runtime.disposition = "terminate"
            position = await driver.advance(position)
            original = self.runtime.decisions[-1][2].operation

            def fail_after_result(_):
                raise OSError("fixture response delivery failed after durable result")

            self.runtime.change_result = fail_after_result
            with self.assertRaisesRegex(OSError, "response delivery"):
                await driver.advance(position)
            self.assertEqual(self.runtime.physical, [original.operation_id])
            snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
            child = snapshot.tasks[0].state
            self.assertEqual(child.values["resource_operation"], asdict(original))
            self.assertNotEqual(snapshot.next, ("input_sync",))
            self.assertEqual(len(self.runtime.decisions), 1)
            self.assertEqual(self.runtime.read("result:" + original.operation_id)["operation"], asdict(original))
            await driver.stop_and_drain(timeout=2)

    async def test_wrong_original_operation_and_result_are_rejected(self):
        changes = (
            ("decision", lambda value: replace(value, boundary=replace(value.boundary,
                launch_result_ref={**value.boundary.launch_result_ref, "sha256": "0" * 64}))),
            ("decision", lambda value: replace(value, operation=replace(value.operation, sequence=2))),
            ("decision", lambda value: replace(value, operation=replace(value.operation,
                invocation={**value.operation.invocation, "workspace_id": "foreign_workspace"}))),
            ("decision", lambda value: replace(value, operation=replace(value.operation,
                invocation={**value.operation.invocation, "arguments_hash": "0" * 64}))),
            ("decision", lambda value: replace(value, operation=replace(value.operation,
                invocation={**value.operation.invocation, "execution_workspace_ref": {
                    **value.operation.invocation["execution_workspace_ref"], "classification": "redacted_projection"}}))),
            ("result", lambda value: replace(value, operation=replace(value.operation, operation="terminate"))),
        )
        for index, (stage, change) in enumerate(changes):
            with self.subTest(stage=stage, index=index):
                self.runtime.close()
                self.runtime = ResourceRuntime(self.root / f"negative-{index}.db")
                self.runtime.disposition = "query"
                async with open_checkpoint_store(self.root / f"negative-graph-{index}.db") as saver:
                    driver = self.driver(saver)
                    position = await self.park(driver)
                    if stage == "decision":
                        self.runtime.change_decision = change
                    else:
                        position = await driver.advance(position)
                        self.runtime.change_result = change
                    with self.assertRaises(ResourceGraphError):
                        await driver.advance(position)
                    self.assertEqual(len(self.runtime.physical), 0 if stage == "decision" else 1)
                    self.assertNotEqual((await driver.graph.aget_state(driver.config)).next, ("input_sync",))
                    await driver.stop_and_drain(timeout=2)

    async def test_operation_limit_and_explicit_unknown_decision_park_without_execution(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver, maximum=1)
            position = await self.park(driver)
            self.runtime.disposition = "query"
            position = await driver.advance(position)
            position = await driver.advance(position)
            self.assertEqual(self.runtime.physical, ["operation_1"])
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "resource_blocked")
            self.runtime.disposition = "settled"
            for _ in range(2):
                position = await driver.advance(position)
                self.assertEqual(position.tasks[-1].node, "resource_blocked")
            self.assertEqual(self.runtime.physical, ["operation_1"])
            await driver.stop_and_drain(timeout=2)
        self.reopen_runtime()
        async with open_checkpoint_store(self.root / "unknown-graph.db") as saver:
            driver = self.driver(saver)
            position = await self.park(driver)
            self.runtime.disposition = "unknown"
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "resource_blocked")
            self.assertEqual(self.runtime.physical, [])
            await driver.stop_and_drain(timeout=2)

    async def test_marker_and_old_graph_identity_refuse_before_runtime(self):
        changes = (
            {"resource_protocol": "old"},
            {"resource_protocol": None},
            {"resource_boundary": asdict(replace(self.boundary,
                identity=replace(self.identity, graph_version="devflow-run-graph-v1", state_schema_version=3)))},
        )
        for index, change in enumerate(changes):
            async with open_checkpoint_store(self.root / f"marker-{index}.db") as saver:
                driver = self.driver(saver)
                position = await driver.start({**self.initial(), **change})
                position = await driver.advance(position)
                with self.assertRaises(ResourceGraphError):
                    await driver.advance(position)
                self.assertEqual(self.runtime.decisions, [])
                self.assertEqual(self.runtime.physical, [])
                await driver.stop_and_drain(timeout=2)
        for maximum in (0, 1025, True, 1.0):
            with self.assertRaises(ValueError):
                compile_resource_graph(self.runtime, max_operations=maximum)


if __name__ == "__main__":
    if len(sys.argv) == 4:
        asyncio.run(worker(*sys.argv[1:]))
    else:
        unittest.main()
