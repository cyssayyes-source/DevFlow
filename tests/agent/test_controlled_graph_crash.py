"""Combined graph crash windows over a real saver and durable fixture receipts.

The child is killed after a fixture tool result commits but before the graph
receives it. This is not production epoch takeover or physical tool recovery.
"""

import asyncio
from dataclasses import asdict
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.run_graph import compile_controlled_run_graph
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.application.runs.graph import GraphIdentity, GraphPosition, ResumeIntent
from tests.agent.test_controlled_run_graph import ControlledRuntime


class CrashRuntime(ControlledRuntime):
    def __init__(self, path):
        super().__init__(path)
        self.disposition = "ready"
        self.block_result = False
        self.db.execute("CREATE TABLE IF NOT EXISTS fixture_dispatches(call_id TEXT NOT NULL)")
        self.db.commit()

    async def execute_tool_once(self, identity, group, call):
        original = self.receipt(call.call_id)
        if original is None:
            with self.db:
                self.db.execute("INSERT INTO fixture_dispatches VALUES (?)", (call.call_id,))
        result = await super().execute_tool_once(identity, group, call)
        if self.block_result:
            print(json.dumps({"phase": "result_committed", "observation": asdict(result)}), flush=True)
            await asyncio.Event().wait()
        return result


def adapter(runtime, saver, identity):
    return DurableGraphAdapter(compile_controlled_run_graph(runtime, saver,
        retry_resolver=runtime, max_tool_calls=4), saver, identity)


async def worker(root, encoded, outcome):
    position = decode_graph_document(encoded.encode(), expected_type=GraphPosition)
    runtime = CrashRuntime(root / "receipts.sqlite3")
    runtime.block_result, runtime.unknown = True, outcome == "unknown"
    try:
        async with open_checkpoint_store(root / "checkpoints.sqlite3") as saver:
            driver = adapter(runtime, saver, position.identity)
            await driver.advance(position)
    finally:
        runtime.close()


class ControlledGraphCrashTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "checkpoints.sqlite3"
        self.runtime = CrashRuntime(self.root / "receipts.sqlite3")
        self.addCleanup(lambda: self.runtime.close())
        self.identity = GraphIdentity("run-1", "thread-1", 1,
            CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    def reopen_runtime(self):
        self.runtime.close()
        self.runtime = CrashRuntime(self.root / "receipts.sqlite3")

    def receipts(self):
        return self.runtime.db.execute("SELECT * FROM receipts ORDER BY key").fetchall()

    def dispatches(self):
        return self.runtime.db.execute("SELECT call_id FROM fixture_dispatches ORDER BY rowid").fetchall()

    async def stop(self, driver):
        proof = await driver.stop_and_drain(timeout=5)
        self.assertTrue(proof.driver_stopped and proof.writers_stopped)
        self.assertEqual(proof.pending_writes, 0)

    async def advance(self, saver, position):
        driver = adapter(self.runtime, saver, self.identity)
        try:
            result = await driver.advance(position)
        finally:
            await self.stop(driver)
        if not result.waits:
            self.assertEqual((await driver.inspect_stopped_boundary(result)).position, result)
        return result

    async def until(self, saver, position, predicate):
        for _ in range(30):
            if predicate(position):
                return position
            position = await self.advance(saver, position)
        self.fail("Combined graph did not reach the expected bounded position")

    async def approve(self, saver, position, call_id):
        self.assertEqual(len(position.waits), 1)
        target = position.waits[0]
        self.assertEqual(target.binding.wait_id, "wait:approval-request:" + call_id)
        driver = adapter(self.runtime, saver, self.identity)
        try:
            result = await driver.resume(position, ResumeIntent(
                "intent:" + call_id, target, "decision", "decision:" + call_id))
        finally:
            await self.stop(driver)
        evidence = await driver.inspect_wait(target.binding)
        self.runtime.confirm(evidence)
        self.runtime.authorize_fixture_call(call_id, evidence)
        return result

    async def execution_boundary(self):
        async with open_checkpoint_store(self.path) as saver:
            driver = adapter(self.runtime, saver, self.identity)
            try:
                position = await driver.start({"identity": asdict(self.identity), "trigger_ref": "initial-snapshot",
                    "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
            finally:
                await self.stop(driver)
            position = await self.until(saver, position, lambda value: bool(value.waits))
            self.assertEqual([item.disposition for item in self.runtime.resolutions], ["ready"])
            self.assertEqual(self.runtime.model_requests, ["planner", "actor"])
            position = await self.approve(saver, position, "call-one")
            position = await self.until(saver, position, lambda value: value.tasks[-1].node == "execute_one_tool")
            self.assertEqual(self.dispatches(), [])
            self.assertEqual(self.runtime.executed, [])
            return position

    async def crash_after_result(self, position, outcome):
        process = subprocess.Popen([sys.executable, "-m", "tests.agent.test_controlled_graph_crash",
            str(self.root), encode_graph_document(position).decode(), outcome],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            marker = await asyncio.wait_for(asyncio.to_thread(process.stdout.readline), 45)
            self.assertTrue(marker, "Child exited before committing its original fixture result")
            value = json.loads(marker)
            self.assertEqual(value, {"phase": "result_committed", "observation": {
                "call_id": "call-one", "kind": outcome, "evidence_ref": "result-call-one"}})
            self.assertIsNone(process.poll())
        finally:
            if process.poll() is None:
                process.kill()
            await asyncio.to_thread(process.wait, 15)
            process.stdout.close()
            process.stderr.close()
        self.assertIsNotNone(process.returncode)
        self.assertNotEqual(process.returncode, 0)

    async def assert_crash_recovery(self, outcome):
        original = await self.execution_boundary()
        before = dict(self.receipts())
        self.reopen_runtime()
        await self.crash_after_result(original, outcome)
        self.reopen_runtime()
        committed = dict(self.receipts())
        self.assertEqual(set(committed) - before.keys(), {"call-one"})
        self.assertEqual({key: committed[key] for key in before}, before)
        self.assertEqual(self.dispatches(), [("call-one",)])
        self.assertEqual(self.runtime.receipt("call-one")["kind"], outcome)
        async with open_checkpoint_store(self.path) as saver:
            driver = adapter(self.runtime, saver, self.identity)
            self.assertEqual(await driver.inspect(), original)
            await self.stop(driver)
            facts = await driver.inspect_stopped_boundary(original)
            self.assertEqual(facts.position, original)
            self.assertEqual(facts.control_status, "not_control")
            position = await self.advance(saver, original)
            self.assertEqual(self.dispatches(), [("call-one",)])
            self.assertEqual(self.runtime.executed, [])
            self.assertEqual(self.runtime.model_calls, [])
            self.assertEqual(self.runtime.prepare_calls, 0)
            if outcome == "known":
                position = await self.until(saver, position, lambda value: bool(value.waits))
                self.assertIsNone(self.runtime.receipt("approved:call-two"))
                self.assertIsNone(self.runtime.receipt("call-two"))
                self.assertEqual(self.dispatches(), [("call-one",)])
                position = await self.approve(saver, position, "call-two")
                self.runtime.route = "paused"
                position = await self.until(saver, position, lambda value: value.tasks[-1].node == "recheck_after_wait")
            else:
                position = await self.until(saver, position, lambda value: value.next_nodes == ("input_sync",))
                state = (await driver.graph.aget_state(driver.config)).values
                self.assertEqual(state["tool_cycle_result"], "recovery_required")
                self.assertIsNone(self.runtime.receipt("prepare:wait:approval-request:call-two"))
                self.assertIsNone(self.runtime.receipt("call-two"))
                self.assertEqual(dict(self.receipts()), committed)
            preserved = dict(self.receipts())
        self.reopen_runtime()
        async with open_checkpoint_store(self.path) as saver:
            driver = adapter(self.runtime, saver, self.identity)
            self.assertEqual(await driver.inspect(), position)
            await self.stop(driver)
            await driver.inspect_stopped_boundary(position)
            self.assertEqual(dict(self.receipts()), preserved)
            self.assertEqual(self.dispatches(), [("call-one",)])
            if outcome == "known":
                self.runtime.route = "proceed"
                position = await self.until(saver, position, lambda value: value.next_nodes == ("input_sync",))
                self.assertEqual(self.dispatches(), [("call-one",), ("call-two",)])
                self.assertEqual(self.runtime.executed, ["call-two"])
                self.assertEqual(self.runtime.receipt("consumed:wait:approval-request:call-one"), "intent:call-one")
                self.assertEqual(self.runtime.receipt("consumed:wait:approval-request:call-two"), "intent:call-two")
            else:
                self.assertEqual(self.runtime.executed, [])
            self.assertEqual(self.runtime.model_calls, [])
            self.assertEqual(self.runtime.model_requests, [])
            self.assertEqual(self.runtime.resolutions, [])
            self.assertEqual(self.runtime.legacy_checks, 0)

    async def test_committed_known_result_survives_kill_before_checkpoint_without_redispatch(self):
        await self.assert_crash_recovery("known")

    async def test_committed_unknown_result_survives_kill_and_cannot_authorize_next_call(self):
        await self.assert_crash_recovery("unknown")


if __name__ == "__main__":
    asyncio.run(worker(Path(sys.argv[1]), sys.argv[2], sys.argv[3]))
