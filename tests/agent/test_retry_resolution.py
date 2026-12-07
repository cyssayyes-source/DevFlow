"""Candidate graph contracts with a durable fixture, not A retry authorization."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.run_graph import compile_retry_resolution_run_graph, compile_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.agent import ModelGraphError, ModelOutcome, PreparedModelStep
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from devflow.runtime.ports.model_retry_resolution import (
    ModelRetryResolution, RETRY_RESOLUTION_GRAPH_VERSION, RETRY_RESOLUTION_STATE_VERSION,
)
from tests.agent.test_run_graph import AgentRuntimeFixture


def decode_resolution(raw):
    return ModelRetryResolution(
        GraphIdentity(**raw["identity"]), PreparedModelStep(**raw["step"]),
        ModelOutcome(**raw["original_outcome"]), raw["disposition"], raw["decision_ref"],
    )


class RetryRuntime(AgentRuntimeFixture):
    def __init__(self, path):
        super().__init__(path)
        self.disposition = "wait"
        self.calls = []
        self.resolutions = []
        self.legacy_checks = 0
        self.change = lambda value: value
        self.fail_after_receipt = False
        self.error = None

    async def request_model_once(self, identity, step):
        self.calls.append(step)
        if not self.db.execute("SELECT 1 FROM receipts WHERE key='first-attempt'").fetchone():
            result = ModelOutcome(step.model_step_id, "retry_wait", "original-attempt",
                                  retry_ref="original-retry", error_code="SOURCE_REVOKED")
            self.put("first-attempt", asdict(result))
            return result
        return await super().request_model_once(identity, step)

    async def model_retry_ready(self, identity, step, outcome):
        self.legacy_checks += 1
        return False

    async def resolve_model_retry(self, identity, step, outcome):
        if self.error is not None:
            raise self.error
        stored = self.db.execute("SELECT value FROM receipts WHERE key='terminal-resolution'").fetchone()
        if stored:
            value = decode_resolution(json.loads(stored[0]))
        else:
            value = ModelRetryResolution(identity, step, outcome, self.disposition,
                                         "resolution-" + self.disposition)
            self.put(value.decision_ref, asdict(value))
            if value.disposition != "wait":
                self.put("terminal-resolution", asdict(value))
        self.resolutions.append(value)
        if self.fail_after_receipt:
            print("resolution-committed", flush=True)
            await asyncio.Event().wait()
        return self.change(value)


async def committed_worker(root, encoded):
    position = decode_graph_document(encoded, expected_type=GraphPosition)
    runtime = RetryRuntime(root / "ledger.db")
    runtime.disposition, runtime.fail_after_receipt = "superseded", True
    try:
        async with open_checkpoint_store(root / "graph.db") as saver:
            driver = DurableGraphAdapter(compile_retry_resolution_run_graph(
                runtime, saver, retry_resolver=runtime, max_tool_calls=4), saver, position.identity)
            await driver.advance(position)
    finally:
        runtime.close()


class RetryResolutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.identity = GraphIdentity("run-1", "thread-1", 1,
                                      RETRY_RESOLUTION_GRAPH_VERSION, RETRY_RESOLUTION_STATE_VERSION)
        self.runtime = RetryRuntime(self.root / "ledger.db")

    def tearDown(self):
        self.runtime.close()
        self.directory.cleanup()

    def initial(self):
        return {"identity": asdict(self.identity), "trigger_ref": "initial-snapshot",
                "input_cursor": {"applied_input_seq": 0, "context_revision": 0}}

    def driver(self, saver):
        return DurableGraphAdapter(compile_retry_resolution_run_graph(
            self.runtime, saver, retry_resolver=self.runtime, max_tool_calls=4), saver, self.identity)

    async def retry_boundary(self, driver):
        position = await driver.start(self.initial())
        for _ in range(10):
            if position.tasks[-1].node == "retry_gate":
                self.assertEqual(len(self.runtime.calls), 1)
                return position
            position = await driver.advance(position)
        self.fail("Missing original retry boundary")

    async def input_sync(self, driver, position):
        for _ in range(6):
            if position.next_nodes == ("input_sync",):
                return position
            position = await driver.advance(position)
        self.fail("Superseded retry did not return through the parent")

    async def test_superseded_original_attempt_returns_to_input_sync_without_dispatch(self):
        self.runtime.disposition = "superseded"
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.retry_boundary(driver)
            original = self.runtime.calls[0]
            position = await driver.advance(position)
            await driver.stop_and_drain(timeout=2)
        self.runtime.close()
        self.runtime = RetryRuntime(self.root / "ledger.db")
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            position = await self.input_sync(driver, position)
            values = (await driver.graph.aget_state(driver.config)).values
            resolution = decode_resolution(values["model_retry_resolution"])
            self.assertEqual(resolution.step, original)
            self.assertEqual(resolution.original_outcome.attempt_id, "original-attempt")
            self.assertEqual(resolution.original_outcome.retry_ref, "original-retry")
            self.assertEqual(resolution.original_outcome.error_code, "SOURCE_REVOKED")
            self.assertEqual(resolution.decision_ref, "resolution-superseded")
            self.assertEqual(ModelOutcome(**values["model_outcome"]), ModelOutcome(
                original.model_step_id, "stale", "original-attempt", error_code="MODEL_RETRY_SUPERSEDED"))
            await driver.stop_and_drain(timeout=2)
            self.assertEqual((await driver.inspect_stopped_boundary(position)).control_status, "not_control")
            self.assertEqual(self.runtime.calls, [])
            self.assertEqual(self.runtime.executed, [])
            self.assertEqual(self.runtime.resolutions, [])
            self.assertEqual(self.runtime.db.execute("SELECT count(*) FROM receipts WHERE key IN ('plan','loop')").fetchone()[0], 0)

    async def test_wait_reopens_original_retry_then_ready_uses_same_prepared_input(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.retry_boundary(driver)
            step = self.runtime.calls[0]
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "retry_gate")
            self.assertEqual(self.runtime.resolutions[-1].disposition, "wait")
            self.assertEqual(len(self.runtime.calls), 1)
            self.assertEqual(self.runtime.legacy_checks, 0)
            await driver.stop_and_drain(timeout=2)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.model_retry.step, step)
            self.assertEqual(facts.model_retry.outcome.retry_ref, "original-retry")
        self.runtime.close()
        self.runtime = RetryRuntime(self.root / "ledger.db")
        self.runtime.disposition = "ready"
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), position)
            ready = await driver.advance(position)
            self.assertEqual(ready.tasks[-1].node, "request_once")
            self.assertEqual(self.runtime.calls, [])
            position = await driver.advance(ready)
            self.assertEqual(self.runtime.calls, [step])
            self.assertEqual(self.runtime.legacy_checks, 0)
            await driver.stop_and_drain(timeout=2)

    async def test_business_receipt_committed_before_graph_checkpoint_replays_after_process_death(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            original = await self.retry_boundary(driver)
            await driver.stop_and_drain(timeout=2)
        worker = subprocess.Popen([sys.executable, "-m", __name__, str(self.root),
                                   encode_graph_document(original).decode()],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            marker = await asyncio.wait_for(asyncio.to_thread(worker.stdout.readline), 30)
            self.assertEqual(marker.strip(), "resolution-committed")
        finally:
            if worker.poll() is None:
                worker.kill()
            await asyncio.to_thread(worker.wait, 15)
            worker.stdout.close()
            worker.stderr.close()
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            self.assertEqual(await driver.inspect(), original)
            before = self.runtime.db.execute("SELECT * FROM receipts ORDER BY key").fetchall()
            position = await driver.advance(original)
            await self.input_sync(driver, position)
            self.assertEqual(self.runtime.db.execute("SELECT * FROM receipts ORDER BY key").fetchall(), before)
            self.assertEqual(len(self.runtime.calls), 1)
            self.assertEqual(self.runtime.resolutions[-1].disposition, "superseded")
            await driver.stop_and_drain(timeout=2)

    async def test_cross_identity_or_input_receipt_is_rejected_at_actual_retry_gate(self):
        changes = (
            lambda value: replace(value, identity=replace(value.identity, execution_epoch=2)),
            lambda value: replace(value, step=replace(value.step, input_sha256="b" * 64)),
            lambda value: replace(value, original_outcome=replace(value.original_outcome, retry_ref="another-retry")),
        )
        for index, change in enumerate(changes):
            with self.subTest(index=index):
                self.runtime.close()
                self.runtime = RetryRuntime(self.root / f"ledger-{index}.db")
                self.runtime.change, self.runtime.disposition = change, "superseded"
                async with open_checkpoint_store(self.root / f"graph-{index}.db") as saver:
                    driver = self.driver(saver)
                    position = await self.retry_boundary(driver)
                    with self.assertRaisesRegex(ModelGraphError, "original binding"):
                        await driver.advance(position)
                    values = (await driver.graph.aget_state(driver.config)).values
                    self.assertNotEqual(values.get("route"), "input_sync")
                    self.assertEqual(len(self.runtime.calls), 1)
                    await driver.stop_and_drain(timeout=2)

    async def test_resolver_refusal_propagates_without_boolean_fallback(self):
        self.runtime.error = RuntimeError("pause or storage refusal fixture")
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            driver = self.driver(saver)
            position = await self.retry_boundary(driver)
            with self.assertRaisesRegex(RuntimeError, "refusal fixture"):
                await driver.advance(position)
            self.assertEqual(len(self.runtime.calls), 1)
            self.assertEqual(self.runtime.legacy_checks, 0)
            self.assertEqual(self.runtime.resolutions, [])
            await driver.stop_and_drain(timeout=2)

    async def test_compiler_versions_cannot_mix_and_old_graph_keeps_boolean_protocol(self):
        async with open_checkpoint_store(self.root / "graph.db") as saver:
            old = compile_run_graph(self.runtime, saver, max_tool_calls=4)
            new = compile_retry_resolution_run_graph(self.runtime, saver, retry_resolver=self.runtime, max_tool_calls=4)
            with self.assertRaises(GraphConflict):
                DurableGraphAdapter(old, saver, self.identity)
            for identity in (replace(self.identity, graph_version="devflow-run-graph-v1", state_schema_version=3),
                             replace(self.identity, state_schema_version=3)):
                with self.assertRaises(GraphConflict):
                    DurableGraphAdapter(new, saver, identity)
            async with saver.hold_absent_thread(self.identity.graph_thread_id):
                pass
            self.identity = replace(self.identity, graph_version="devflow-run-graph-v1", state_schema_version=3)
            driver = DurableGraphAdapter(old, saver, self.identity)
            position = await self.retry_boundary(driver)
            position = await driver.advance(position)
            self.assertEqual(position.tasks[-1].node, "retry_gate")
            self.assertEqual(self.runtime.legacy_checks, 1)
            self.assertEqual(self.runtime.resolutions, [])
            await driver.stop_and_drain(timeout=2)


class RetryResolutionValueTests(unittest.TestCase):
    def test_invalid_bound_values_are_rejected_and_port_is_framework_free(self):
        identity = GraphIdentity("run", "thread", 1, RETRY_RESOLUTION_GRAPH_VERSION, RETRY_RESOLUTION_STATE_VERSION)
        step = PreparedModelStep("request", "step", "actor", "input", "a" * 64)
        outcome = ModelOutcome("step", "retry_wait", "attempt", retry_ref="retry", error_code="limited")
        value = ModelRetryResolution(identity, step, outcome, "wait", "receipt")
        for fields in ({"identity": {}}, {"step": {}}, {"original_outcome": {}},
                       {"disposition": True}, {"disposition": "stale"}, {"decision_ref": ""},
                       {"decision_ref": "a" * 513}, {"original_outcome": replace(outcome, model_step_id="other")},
                       {"original_outcome": ModelOutcome("step", "stale", "attempt", error_code="stale")}):
            with self.subTest(fields=fields), self.assertRaises(ModelGraphError):
                replace(value, **fields)
        result = subprocess.run([sys.executable, "-c", "import sys; import devflow.runtime.ports.model_retry_resolution; "
            "assert not any(x.split('.')[0] in {'langgraph','langchain_core','openai'} for x in sys.modules)"],
            capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    asyncio.run(committed_worker(Path(sys.argv[1]), sys.argv[2].encode()))
