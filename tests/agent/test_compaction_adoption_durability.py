"""Actual adoption commit survives owner death; history is not new send authority."""

import asyncio
from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event
import traceback
import unittest
from unittest.mock import patch

from devflow.agent.adopted_successor_run import compile_compaction_adopted_run_graph
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.compaction_adoption import CompactionAdoptionService
from devflow.runtime.compaction_adoption_records import load_adoption_record
from devflow.agent.ports import ModelRoleRequest
from devflow.application.runs.graph import GraphPosition
from tests.runtime import test_successor_execution as support


def table_facts(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        facts = {}
        tables = connection.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()
        for (name,) in tables:
            quoted = '"' + name.replace('"', '""') + '"'
            rows = list(connection.execute("SELECT * FROM " + quoted))
            encoded = sorted(canonical_bytes([
                {"bytes": value.hex()} if isinstance(value, bytes) else value for value in row
            ]) for row in rows)
            facts[name] = {"rows": len(rows), "sha256": sha256(b"\n".join(encoded)).hexdigest()}
        return facts


def artifact_facts(root):
    return {path.relative_to(root).as_posix(): {"size": path.stat().st_size,
            "sha256": sha256(path.read_bytes()).hexdigest()}
            for path in sorted(root.rglob("*")) if path.is_file()}


class _ChildFixture(support.SuccessorExecutionFixture, unittest.IsolatedAsyncioTestCase):
    pass


async def commit_worker(parent):
    # Keep all child artifacts under the parent's owned TemporaryDirectory.
    temporary_directory = tempfile.TemporaryDirectory
    fixture = _ChildFixture()
    with patch("tests.runtime.support.tempfile.TemporaryDirectory",
               side_effect=lambda *, dir: temporary_directory(dir=parent)):
        fixture.setUp()
    await fixture.asyncSetUp()
    await fixture.pending()
    await fixture.at_child("successor_adoption_gate")
    fixture.assert_original_send()
    before = table_facts(fixture.root / "business.sqlite3")
    checkpoint_path = Path(fixture.saver.store_path)
    checkpoints = table_facts(checkpoint_path)
    artifacts = artifact_facts(fixture.root / "artifacts")
    service = CompactionAdoptionService(fixture.coordinator, fixture.runtime)
    original = service._adopt

    def committed(proof, check_graph):
        adopted = original(proof, check_graph)
        with fixture.db.transaction() as tx:
            fixture.assertEqual(load_adoption_record(tx, fixture.identity, fixture.successor.request), adopted)
        fixture.assert_original_send()
        print(json.dumps({
            "phase": "adoption_committed_before_delivery", "root": str(fixture.root),
            "position": encode_graph_document(fixture.position).decode(),
            "request": asdict(fixture.successor.request),
            "adoption_sha256": sha256(canonical_bytes(asdict(adopted))).hexdigest(),
            "before": before, "committed": table_facts(fixture.root / "business.sqlite3"),
            "checkpoint_path": str(checkpoint_path), "checkpoints": checkpoints,
            "artifacts": artifacts, "requests": len(fixture.requests),
            "closes": [item.closes for item in fixture.transports],
        }), flush=True)
        Event().wait()
        raise AssertionError("The parent must terminate the original committed worker")

    with patch.object(service, "_adopt", side_effect=committed):
        await service.adopt(fixture.position)


class _ReadOnlyRuntime:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        async def refuse(*args, **kwargs):
            self.calls.append(name)
            raise AssertionError("Historical inspection invoked runtime: " + name)
        return refuse


class AdoptionDurabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_commit_survives_killed_worker_without_new_adoption_or_send(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = Path(__file__).resolve().parents[2]
            environment = os.environ.copy()
            environment["PYTHONPATH"] = os.pathsep.join((str(repository / "backend" / "src"), str(repository)))
            process = await asyncio.create_subprocess_exec(sys.executable, "-m", __name__,
                "--commit-worker", str(root), cwd=repository, env=environment,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=1024 * 1024,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            errors = asyncio.create_task(process.stderr.read())
            try:
                line = await asyncio.wait_for(process.stdout.readline(), 240)
                if not line:
                    await asyncio.wait_for(process.wait(), 10)
                    self.fail("Original adoption worker failed: " + (await errors).decode(errors="replace"))
                committed = json.loads(line)
                self.assertEqual(committed["phase"], "adoption_committed_before_delivery")
                self.assertIsNone(process.returncode)
            finally:
                if process.returncode is None:
                    process.kill()
                await asyncio.wait_for(process.wait(), 15)
                diagnostic = (await asyncio.wait_for(errors, 15)).decode(errors="replace")
            self.assertNotEqual(process.returncode, 0, diagnostic)
            original_root = Path(committed["root"]).resolve()
            self.assertTrue(original_root.is_relative_to(root.resolve()))
            checkpoint_path = Path(committed["checkpoint_path"]).resolve()
            self.assertTrue(checkpoint_path.is_relative_to(original_root))
            self.assertEqual((committed["requests"], committed["closes"]), (1, [1]))
            before, after = committed["before"], committed["committed"]
            self.assertEqual(set(before), set(after))
            self.assertEqual({name for name in before if before[name] != after[name]},
                             {"compaction_adoptions", "command_receipts"})
            for name in ("compaction_adoptions", "command_receipts"):
                self.assertEqual(after[name]["rows"], before[name]["rows"] + 1)

            position = decode_graph_document(committed["position"].encode(), expected_type=GraphPosition)
            request = ModelRoleRequest(**committed["request"])
            database = SqliteDatabase(original_root / "business.sqlite3")
            self.assertEqual(table_facts(database.path), after)
            with DataDirectoryLease(original_root):
                with database.transaction() as tx:
                    adopted = load_adoption_record(tx, position.identity, request)
                    self.assertIsNotNone(adopted)
                    self.assertEqual(sha256(canonical_bytes(asdict(adopted))).hexdigest(),
                                     committed["adoption_sha256"])
                    self.assertEqual(adopted.proof.position, position)
                    self.assertEqual(adopted.proof.link.preparation.ordinal, 2)
                    step = adopted.proof.link.preparation.step
                    self.assertEqual(tx.execute("SELECT status FROM model_steps WHERE id=?",
                                                (step.model_step_id,)).fetchone()[0], "prepared")
                    self.assertIsNone(tx.execute("SELECT 1 FROM model_attempts WHERE model_step_id=?",
                                                 (step.model_step_id,)).fetchone())
                    self.assertIsNotNone(tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=?",
                                                    (position.identity.run_id,)).fetchone())
                runtime = _ReadOnlyRuntime()
                async with open_checkpoint_store(checkpoint_path) as saver:
                    graph = compile_compaction_adopted_run_graph(runtime, saver, logical_runtime=runtime,
                        retry_resolver=runtime, compaction_runtime=runtime, successor_runtime=runtime,
                        adoption_runtime=runtime, max_tool_calls=1)
                    reader = DurableGraphAdapter(graph, saver, position.identity)
                    try:
                        self.assertEqual(await reader.inspect(), position)
                    finally:
                        stopped = await reader.stop_and_drain(timeout=5)
                        self.assertTrue(stopped.driver_stopped and stopped.writers_stopped)
                    proof = await reader.inspect_compaction_link(position)
                    self.assertEqual(proof, adopted.proof)
                    with self.assertRaises(GraphConflict):
                        await reader.verify_successor_adoption(position.identity, proof.link)
                    with self.assertRaises(GraphConflict):
                        await reader.verify_successor_step(position.identity, proof.link)
                    self.assertEqual(runtime.calls, [])
                    self.assertEqual(table_facts(checkpoint_path), committed["checkpoints"])
                with database.transaction() as tx:
                    self.assertEqual(load_adoption_record(tx, position.identity, request), adopted)
                self.assertEqual(table_facts(database.path), after)
            self.assertEqual(table_facts(checkpoint_path), committed["checkpoints"])
            self.assertEqual(artifact_facts(original_root / "artifacts"), committed["artifacts"])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--commit-worker":
        try:
            from langchain_openai import ChatOpenAI
            asyncio.run(commit_worker(Path(sys.argv[2])))
        except BaseException:
            traceback.print_exc()
            sys.stderr.flush()
            os._exit(1)
    else:
        unittest.main()
