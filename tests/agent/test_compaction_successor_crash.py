"""State11 process-death recovery with explicitly synthetic business receipts.

The parent kills and joins its child before reopening the exact same identity.
This is not epoch takeover, production adoption, or a Provider dispatch test.
"""

import asyncio
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from devflow.agent.adopted_successor_run import compile_compaction_adopted_run_graph
from devflow.agent.compaction_documents import compaction_request, compaction_retry
from devflow.agent.dispatch import require_dispatch_position
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.successor_run import document, prepared_link, successor
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.agent import ModelGraphError, ModelOutcome
from devflow.runtime.ports.compaction_adopted import ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from tests.agent.test_compaction_adopted_run import AdoptedFixture


class DurableSuccessorFixture(AdoptedFixture):
    def __init__(self, path):
        super().__init__(path)
        self.block_phase = None
        selected = self.db.execute("SELECT value FROM receipts WHERE key LIKE 'selection:%'").fetchall()
        if len(selected) > 1:
            raise AssertionError("Crash fixture requires a single original selection")
        if selected:
            self.binding = compaction_request(json.loads(selected[0][0]))
        registered = self.read("fixture-successor")
        if registered is not None:
            self.successor = successor(registered)
            if self.successor.compaction != self.binding:
                raise AssertionError("Restored successor changed its original selection")
        adopted = self.read("fixture-adoption")
        if adopted is not None:
            self.link = prepared_link(adopted)
            if self.link.successor != self.successor:
                raise AssertionError("Restored adoption changed its original registration")

    def read(self, key):
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        return None if row is None else json.loads(row[0])

    async def committed(self, phase, identity, value):
        if self.block_phase == phase:
            print(json.dumps({"phase": phase, "value": value,
                "position": encode_graph_document(require_dispatch_position(identity)).decode()}), flush=True)
            await asyncio.Event().wait()

    async def load_compaction_successor(self, identity, request):
        if self.successor is None:
            result = await super().load_compaction_successor(identity, request)
            self.put("fixture-successor", document(result))
        else:
            await self.driver.verify_successor_route(identity, request)
            if self.successor.compaction != request:
                raise AssertionError("Successor route changed the original request")
        return self.successor

    async def prepare_successor_step(self, identity, binding):
        if binding != self.successor:
            raise AssertionError("Preparation changed the durable successor")
        result = await super().prepare_successor_step(identity, binding)
        await self.committed("preparation", identity, asdict(result))
        return result

    async def require_successor_adopted(self, identity, link):
        # Recheck current fixture authorization even when the old receipt exists.
        await super().require_successor_adopted(identity, link)
        self.put("fixture-adoption", document(link))
        await self.committed("adoption", identity, document(link))

    async def request_model_once(self, identity, step):
        if step.role == "compactor":
            return await super().request_model_once(identity, step)
        if not self.adopted or self.link is None or self.link.preparation.step != step:
            raise ModelGraphError("Fixture current adoption refused")
        await self.driver.verify_successor_step(identity, self.link)
        key = "fixture-outcome:" + step.model_step_id
        recorded = self.read(key)
        if recorded is None:
            result = await super().request_model_once(identity, step)
            self.put("fixture-dispatch:" + step.model_step_id, {
                "identity": asdict(identity), "step": asdict(step), "link": document(self.link),
            })
            self.put(key, asdict(result))
        else:
            result = ModelOutcome(**recorded)
            dispatched = self.read("fixture-dispatch:" + step.model_step_id)
            if dispatched != {"identity": asdict(identity), "step": asdict(step), "link": document(self.link)}:
                raise AssertionError("Outcome replay changed the original dispatched input")
        await self.committed("outcome", identity, asdict(result))
        return result

    async def resolve_model_retry(self, identity, step, outcome):
        if step.role == "compactor":
            return await super().resolve_model_retry(identity, step, outcome)
        position = await self.driver.verify_successor_step(identity, self.link, outcome=outcome)
        key = "fixture-retry:" + sha256(encode_graph_document(position)).hexdigest()
        recorded = self.read(key)
        if recorded is None:
            result = await super().resolve_model_retry(identity, step, outcome)
            self.put(key, asdict(result))
        else:
            result = compaction_retry(recorded)
            if (result.identity, result.step, result.original_outcome) != (identity, step, outcome):
                raise AssertionError("Retry replay changed the original request or outcome")
        await self.committed("retry", identity, asdict(result))
        return result


def adapter(runtime, saver, identity):
    graph = compile_compaction_adopted_run_graph(runtime, saver, logical_runtime=runtime,
        retry_resolver=runtime, compaction_runtime=runtime, successor_runtime=runtime,
        adoption_runtime=runtime, max_tool_calls=4)
    driver = DurableGraphAdapter(graph, saver, identity)
    runtime.driver = driver
    return driver


async def crash_worker(root, encoded, phase):
    position = decode_graph_document(encoded.encode(), expected_type=GraphPosition)
    runtime = DurableSuccessorFixture(root / "receipts.sqlite3")
    runtime.block_phase = phase
    runtime.successor_retry = phase == "retry"
    runtime.retry_disposition = "superseded"
    try:
        async with open_checkpoint_store(root / "checkpoints.sqlite3") as saver:
            await adapter(runtime, saver, position.identity).advance(position)
    finally:
        runtime.close()


class SuccessorCrashTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "checkpoints.sqlite3"
        self.runtime = DurableSuccessorFixture(self.root / "receipts.sqlite3")
        self.addCleanup(lambda: self.runtime.close())
        self.identity = GraphIdentity("run-1", "thread-1", 1, ADOPTED_GRAPH_VERSION, ADOPTED_STATE_VERSION)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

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
        self.assertEqual((await driver.inspect_stopped_boundary(result)).position, result)
        return result

    async def until(self, saver, position, predicate):
        for _ in range(30):
            if predicate(position):
                return position
            position = await self.advance(saver, position)
        self.fail("Successor did not reach its original boundary")

    def receipts(self):
        return dict(self.runtime.db.execute("SELECT key,value FROM receipts ORDER BY key"))

    async def rows(self, saver):
        result = []
        for table in ("checkpoints", "writes"):
            result.append(tuple(await saver.conn.execute_fetchall(f"SELECT * FROM {table} ORDER BY rowid")))
        return tuple(result)

    async def kill_after_commit(self, position, phase):
        self.runtime.close()
        process = None
        try:
            repository = Path(__file__).resolve().parents[2]
            environment = os.environ.copy()
            environment["PYTHONPATH"] = os.pathsep.join((str(repository / "backend" / "src"), str(repository)))
            process = await asyncio.create_subprocess_exec(sys.executable, "-m",
                "tests.agent.test_compaction_successor_crash", "--commit-worker", str(self.root),
                encode_graph_document(position).decode(), phase, cwd=repository, env=environment,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            line = await asyncio.wait_for(process.stdout.readline(), 45)
            if not line:
                _, errors = await asyncio.wait_for(process.communicate(), 5)
                self.fail("Successor child exited before commit: " + errors.decode(errors="replace"))
            value = json.loads(line)
            self.assertEqual((value["phase"], decode_graph_document(value["position"].encode(), expected_type=GraphPosition)),
                             (phase, position))
            self.assertIsNone(process.returncode)
        finally:
            if process is not None:
                if process.returncode is None:
                    process.kill()
                await asyncio.wait_for(process.communicate(), 15)
            self.runtime = DurableSuccessorFixture(self.root / "receipts.sqlite3")
        self.assertNotEqual(process.returncode, 0)
        return value["value"]

    async def exercise(self, phase, *, revoked=False):
        self.runtime.successor_retry = phase == "retry"
        target = {"preparation": "prepare_successor_step", "adoption": "successor_adoption_gate",
                  "outcome": "request_once", "retry": "retry_gate"}[phase]
        async with open_checkpoint_store(self.path) as saver:
            driver = adapter(self.runtime, saver, self.identity)
            try:
                position = await driver.start({"identity": asdict(self.identity), "trigger_ref": "initial-snapshot",
                    "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
            finally:
                await self.stop(driver)
            position = await self.until(saver, position,
                lambda item: item.tasks[0].node == "successor" and item.tasks[-1].node == target)
            registered = document(self.runtime.successor)

        committed_value = await self.kill_after_commit(position, phase)
        committed = self.receipts()
        key = {"preparation": "logical:" + self.runtime.successor.request.request_id,
               "adoption": "fixture-adoption", "outcome": "fixture-outcome:successor_step",
               "retry": "fixture-retry:" + sha256(encode_graph_document(position)).hexdigest()}[phase]
        self.assertEqual(json.loads(committed[key]), committed_value)
        self.assertEqual(document(self.runtime.successor), registered)
        self.runtime.retry_disposition = "ready"
        self.runtime.adopted = not revoked
        async with open_checkpoint_store(self.path) as saver:
            driver = adapter(self.runtime, saver, self.identity)
            before = await self.rows(saver)
            try:
                self.assertEqual(await driver.inspect(), position)
            finally:
                await self.stop(driver)
            facts = await driver.inspect_stopped_boundary(position)
            self.assertEqual(facts.position, position)
            if phase == "retry":
                self.assertEqual(asdict(facts.model_retry.outcome), committed_value["original_outcome"])
                self.assertEqual(asdict(facts.model_retry.step), committed_value["step"])
            self.assertEqual(await self.rows(saver), before)
            self.assertEqual(self.receipts(), committed)
            if revoked:
                with self.assertRaisesRegex(ModelGraphError, "adoption refused"):
                    await self.advance(saver, position)
                self.assertEqual(self.receipts(), committed)
                self.assertEqual(self.runtime.successor_attempts, [])
                return
            result = await self.until(saver, position, lambda item: item.next_nodes == ("dispatch_decision",))
            values = (await self.runtime.driver.graph.aget_state(self.runtime.driver.config)).values
            link = prepared_link(values["compaction_link"])
            self.assertEqual(link, self.runtime.link)
            self.assertEqual(link.successor, self.runtime.successor)
            self.assertEqual(link.preparation.ordinal, 2)
            self.assertEqual(values["model_request"], asdict(self.runtime.binding.original_request))
            self.assertEqual(values["model_outcome"]["kind"], "stale" if phase == "retry" else "accepted")
            if phase == "retry":
                self.assertEqual(values["model_retry_resolution"], committed_value)
                self.assertEqual(values["model_retry_resolution"]["disposition"], "superseded")
                self.assertEqual(values["model_outcome"]["attempt_id"], committed_value["original_outcome"]["attempt_id"])
            elif phase == "outcome":
                self.assertEqual(values["model_outcome"], committed_value)
            elif phase == "preparation":
                self.assertEqual(asdict(link.preparation), committed_value)
            else:
                self.assertEqual(document(link), committed_value)
            after = self.receipts()
            self.assertTrue(all(after[name] == value for name, value in committed.items()))
            for prefix, count in (("logical:", 2), ("fixture-outcome:", 1), ("fixture-dispatch:", 1)):
                self.assertEqual(sum(name.startswith(prefix) for name in after), count)
            self.assertEqual((self.runtime.preparations, self.runtime.attempts, self.runtime.model_requests), ([], [], []))
            self.assertEqual((self.runtime.executed, self.runtime.staged), ([], 0))
            self.assertEqual(len(self.runtime.successor_attempts), 0 if phase in {"outcome", "retry"} else 1)
            self.assertEqual((await self.runtime.driver.inspect_stopped_boundary(result)).control_status, "not_control")

    async def test_preparation_commit_before_checkpoint_reuses_original_ordinal(self):
        await self.exercise("preparation")

    async def test_adoption_commit_before_checkpoint_preserves_original_link(self):
        await self.exercise("adoption")

    async def test_adoption_receipt_does_not_override_current_fixture_refusal_after_death(self):
        await self.exercise("adoption", revoked=True)

    async def test_accepted_receipt_before_checkpoint_does_not_dispatch_again(self):
        await self.exercise("outcome")

    async def test_retry_receipt_before_checkpoint_keeps_original_supersession(self):
        await self.exercise("retry")


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--commit-worker":
        asyncio.run(crash_worker(Path(sys.argv[2]), sys.argv[3], sys.argv[4]))
    else:
        unittest.main()
