"""State9 crash recovery over actual saver and explicitly synthetic receipts.

No epoch takeover, A business admission, Provider or summary publication is
implemented here. The parent proves child exit before reopening the same epoch.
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

from devflow.agent.compaction_documents import compaction_request, compaction_retry
from devflow.agent.compaction_run import compile_compaction_run_graph
from devflow.agent.dispatch import require_dispatch_position
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.runtime.ports.agent import ModelOutcome
from devflow.runtime.ports.compaction_boundary import COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION
from devflow.runtime.ports.graph import GraphIdentity, GraphPosition
from tests.agent.test_compaction_run import CompactionFixture


class DurableCompactionFixture(CompactionFixture):
    def __init__(self, path):
        super().__init__(path)
        self.maximum = 1
        self.block_phase = None
        selected = self.db.execute("SELECT value FROM receipts WHERE key LIKE 'selection:%'").fetchall()
        if len(selected) > 1:
            raise AssertionError("Crash fixture requires its single original selection")
        if selected:
            self.binding = compaction_request(json.loads(selected[0][0]))

    async def committed(self, phase, identity, result):
        if self.block_phase == phase:
            print(json.dumps({"phase": phase, "value": asdict(result),
                "position": encode_graph_document(require_dispatch_position(identity)).decode()}), flush=True)
            await asyncio.Event().wait()
        return result

    async def load_compaction_request(self, identity, original_request):
        result = await super().load_compaction_request(identity, original_request)
        return await self.committed("selection", identity, result)

    async def prepare_compaction_step(self, identity, request):
        result = await super().prepare_compaction_step(identity, request)
        return await self.committed("preparation", identity, result)

    async def request_model_once(self, identity, step):
        if step.role != "compactor":
            raise AssertionError("Compaction crash recovery dispatched the ordinary task")
        await self.driver.verify_compaction_step(identity, self.binding, step)
        key = "fixture-outcome:" + step.model_step_id
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        if row is None:
            result = await super().request_model_once(identity, step)
            self.put(key, asdict(result))
        else:
            result = ModelOutcome(**json.loads(row[0]))
        return await self.committed("outcome", identity, result)

    async def resolve_model_retry(self, identity, step, outcome):
        position = await self.driver.verify_compaction_step(identity, self.binding, step, outcome=outcome)
        key = "fixture-retry:" + sha256(encode_graph_document(position)).hexdigest()
        row = self.db.execute("SELECT value FROM receipts WHERE key=?", (key,)).fetchone()
        if row is None:
            result = await super().resolve_model_retry(identity, step, outcome)
            self.put(key, asdict(result))
        else:
            result = compaction_retry(json.loads(row[0]))
        return await self.committed("retry", identity, result)


def adapter(runtime, saver, identity):
    driver = DurableGraphAdapter(compile_compaction_run_graph(runtime, saver,
        logical_runtime=runtime, retry_resolver=runtime, compaction_runtime=runtime,
        max_tool_calls=4), saver, identity)
    runtime.driver = driver
    return driver


async def crash_worker(root, encoded, phase):
    position = decode_graph_document(encoded.encode(), expected_type=GraphPosition)
    runtime = DurableCompactionFixture(root / "receipts.sqlite3")
    runtime.block_phase = phase
    runtime.retry = phase == "retry"
    runtime.retry_disposition = "superseded"
    try:
        async with open_checkpoint_store(root / "checkpoints.sqlite3") as saver:
            await adapter(runtime, saver, position.identity).advance(position)
    finally:
        runtime.close()


class CompactionCrashTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / "checkpoints.sqlite3"
        self.runtime = DurableCompactionFixture(self.root / "receipts.sqlite3")
        self.addCleanup(lambda: self.runtime.close())
        self.identity = GraphIdentity("run-1", "thread-1", 1, COMPACTION_GRAPH_VERSION, COMPACTION_STATE_VERSION)

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def stop(self, driver):
        proof = await driver.stop_and_drain(timeout=5)
        self.assertTrue(proof.driver_stopped and proof.writers_stopped)
        self.assertEqual(proof.pending_writes, 0)

    async def advance(self, saver, position):
        driver = adapter(self.runtime, saver, self.identity)
        try:
            return await driver.advance(position)
        finally:
            await self.stop(driver)

    async def until(self, saver, position, predicate):
        for _ in range(20):
            if predicate(position):
                return position
            position = await self.advance(saver, position)
        self.fail("Compactor did not reach its expected original boundary")

    def receipts(self):
        return tuple(self.runtime.db.execute("SELECT * FROM receipts ORDER BY key"))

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
            process = await asyncio.create_subprocess_exec(sys.executable, "-m", "tests.agent.test_compaction_crash",
                "--commit-worker", str(self.root), encode_graph_document(position).decode(), phase,
                cwd=repository, env=environment, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            line = await asyncio.wait_for(process.stdout.readline(), 45)
            if not line:
                _, errors = await asyncio.wait_for(process.communicate(), 5)
                self.fail("Compactor worker exited before commit: " + errors.decode(errors="replace"))
            value = json.loads(line)
            self.assertEqual((value["phase"], decode_graph_document(value["position"].encode(), expected_type=GraphPosition)),
                             (phase, position))
            self.assertIsNone(process.returncode)
        finally:
            if process is not None:
                if process.returncode is None:
                    process.kill()
                await asyncio.wait_for(process.communicate(), 15)
            self.runtime = DurableCompactionFixture(self.root / "receipts.sqlite3")
        self.assertNotEqual(process.returncode, 0)
        return value["value"]

    async def exercise(self, phase):
        self.runtime.retry = phase == "retry"
        target = {"selection": "compaction_route", "preparation": "prepare_model_step",
                  "outcome": "request_once", "retry": "retry_gate"}[phase]
        async with open_checkpoint_store(self.path) as saver:
            driver = adapter(self.runtime, saver, self.identity)
            try:
                position = await driver.start({"identity": asdict(self.identity), "trigger_ref": "initial-snapshot",
                    "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
            finally:
                await self.stop(driver)
            position = await self.until(saver, position, lambda value: value.tasks[-1].node == target)

        original = await self.kill_after_commit(position, phase)
        committed = dict(self.receipts())
        key_prefix = {"selection": "selection:", "preparation": "logical:",
                      "outcome": "fixture-outcome:", "retry": "fixture-retry:"}[phase]
        selected = [(key, value) for key, value in committed.items() if key.startswith(key_prefix)]
        self.assertEqual(len(selected), 1)
        self.assertEqual(json.loads(selected[0][1]), original)
        self.runtime.retry_disposition = "ready"
        async with open_checkpoint_store(self.path) as saver:
            driver = adapter(self.runtime, saver, self.identity)
            before = await self.rows(saver)
            self.assertEqual(await driver.inspect(), position)
            await self.stop(driver)
            self.assertEqual(await self.rows(saver), before)
            result = await self.until(saver, position,
                lambda value: value.next_nodes in (("compaction_ready",), ("compaction_result",)))
            proof = await self.runtime.driver.inspect_compaction_result(result)
            self.assertEqual(proof.preparation.ordinal, 1)
            self.assertEqual(proof.request, self.runtime.binding)
            self.assertEqual(proof.request.identity, position.identity)
            self.assertEqual(proof.outcome.kind, "stale" if phase == "retry" else "accepted")
            if phase == "retry":
                self.assertEqual(asdict(proof.retry_resolution), original)
                self.assertEqual(proof.retry_resolution.disposition, "superseded")
                self.assertEqual(proof.outcome.attempt_id, proof.retry_resolution.original_outcome.attempt_id)
            elif phase == "outcome":
                self.assertEqual(asdict(proof.outcome), original)
            elif phase == "preparation":
                self.assertEqual(asdict(proof.preparation), original)
            else:
                self.assertEqual(asdict(proof.request), original)
            after = dict(self.receipts())
            self.assertTrue(all(after[key] == value for key, value in committed.items()))
            self.assertEqual(len([key for key in after if key.startswith("logical:")]), 1)
            self.assertEqual(len([key for key in after if key.startswith("fixture-outcome:")]), 1)
            self.assertEqual(self.runtime.model_requests, [])
            self.assertEqual((self.runtime.executed, self.runtime.staged), ([], 0))
            if phase in {"outcome", "retry"}:
                self.assertEqual(self.runtime.attempts, [])
            if phase != "selection":
                self.assertEqual(self.runtime.preparations, [])
            replay = await self.advance(saver, result)
            replay_proof = await self.runtime.driver.inspect_compaction_result(replay)
            self.assertEqual((replay_proof.request, replay_proof.preparation, replay_proof.outcome),
                             (proof.request, proof.preparation, proof.outcome))
            self.assertEqual(dict(self.receipts()), after)

    async def test_selection_commit_before_route_checkpoint_reuses_original_registration(self):
        await self.exercise("selection")

    async def test_preparation_commit_before_child_checkpoint_reuses_original_ordinal(self):
        await self.exercise("preparation")

    async def test_accepted_fixture_outcome_before_checkpoint_is_reused_without_dispatch(self):
        await self.exercise("outcome")

    async def test_retry_receipt_before_checkpoint_preserves_original_supersession(self):
        await self.exercise("retry")


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--commit-worker":
        asyncio.run(crash_worker(Path(sys.argv[2]), sys.argv[3], sys.argv[4]))
    else:
        unittest.main()
