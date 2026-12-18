"""Original fixture preparation survives process death without send authority."""

import asyncio
from contextlib import closing
from dataclasses import asdict
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from devflow.agent.fallback_run import fallback
from devflow.agent.graph_adapter import GraphConflict
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.agent.logical_model import preparation
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.application.runs.graph import GraphPosition
from devflow.agent.state.logical_model import PreparedLogicalModel
from tests.agent import test_compaction_fallback_run as support


def rows(path, tables):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        return tuple(tuple(connection.execute("SELECT * FROM " + table + " ORDER BY rowid")) for table in tables)


async def preparation_worker(parent):
    temporary = tempfile.TemporaryDirectory
    fixture = support.FallbackRunTests()
    with patch("tests.agent.test_logical_run.tempfile.TemporaryDirectory", side_effect=lambda: temporary(dir=parent)):
        fixture.setUp()
    await fixture.asyncSetUp()
    f = fixture.f
    async with open_checkpoint_store(f.path) as saver:
        position = await f.until(saver, await fixture.result(saver),
                                 lambda item: item.tasks[-1].node == "prepare_fallback_step")
        original = f.runtime.prepare_fallback_step
        before = await f.rows(saver)

        async def committed(identity, fallback):
            prepared = await original(identity, fallback)
            fixture.assertIsInstance(prepared, PreparedLogicalModel)
            fixture.assertEqual(await f.rows(saver), before)
            fixture.assertEqual((len(f.runtime.preparations), len(f.runtime.attempts), f.runtime.fallback_attempts),
                                (2, 1, []))
            print(json.dumps({"phase": "prepared_before_checkpoint", "root": str(f.root),
                "position": encode_graph_document(position).decode(), "prepared": asdict(prepared)}), flush=True)
            await asyncio.Event().wait()
            raise AssertionError("Parent must terminate the original preparation owner")

        with patch.object(f.runtime, "prepare_fallback_step", side_effect=committed):
            await f.advance(saver, position)


class FallbackPreparationDurabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_committed_preparation_survives_death_without_checkpoint_or_send(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        repository = Path(__file__).resolve().parents[2]
        # Embedded Python ignores PYTHONPATH; forward the actual test import paths.
        bootstrap = ("import sys,runpy; sys.path[:0]=" + repr(sys.path)
                     + "; sys.argv=['worker','--preparation-worker',sys.argv[1]]; "
                     + "runpy.run_module('tests.agent.test_fallback_preparation_durability',run_name='__main__')")
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            process = await asyncio.create_subprocess_exec(sys.executable, "-c", bootstrap, str(parent),
                cwd=repository, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                limit=1024 * 1024, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            errors = asyncio.create_task(process.stderr.read())
            try:
                line = await asyncio.wait_for(process.stdout.readline(), 120)
                if not line:
                    await asyncio.wait_for(process.wait(), 10)
                    self.fail("Preparation worker failed: " + (await errors).decode(errors="replace"))
                evidence = json.loads(line)
                self.assertEqual(evidence["phase"], "prepared_before_checkpoint")
                self.assertIsNone(process.returncode)
            finally:
                if process.returncode is None:
                    process.kill()
                await asyncio.wait_for(process.wait(), 15)
                diagnostic = (await asyncio.wait_for(errors, 15)).decode(errors="replace")
            self.assertNotEqual(process.returncode, 0, diagnostic)
            root = Path(evidence["root"]).resolve()
            self.assertTrue(root.is_relative_to(parent.resolve()))
            position = decode_graph_document(evidence["position"].encode(), expected_type=GraphPosition)
            prepared = preparation(evidence["prepared"])
            self.assertIsInstance(prepared, PreparedLogicalModel)
            self.assertEqual(prepared.ordinal, 2)
            business = root / "fallback.sqlite3"
            with closing(sqlite3.connect(business)) as connection:
                logical = connection.execute("SELECT key,value FROM receipts WHERE key LIKE 'logical:%'").fetchall()
            self.assertEqual(len(logical), 2)
            self.assertEqual(preparation(json.loads(dict(logical)["logical:" + prepared.request.request_id])), prepared)
            before_business = rows(business, ("receipts",))
            before_graph = rows(root / "checkpoints.sqlite3", ("checkpoints", "writes"))
            fixture = support.FallbackRunTests()
            fixture.f = SimpleNamespace(identity=position.identity, runtime=support.FallbackFixture(business))
            try:
                async with open_checkpoint_store(root / "checkpoints.sqlite3") as saver:
                    driver = fixture.driver(saver)
                    try:
                        self.assertEqual(await driver.inspect(), position)
                        snapshot = await driver.graph.aget_state(driver.config, subgraphs=True)
                        child = snapshot.tasks[0].state
                        self.assertEqual(child.next, ("prepare_fallback_step",))
                        self.assertNotIn("prepared_fallback", child.values)
                        self.assertNotIn("model_step", child.values)
                        decision = fallback(snapshot.values["compaction_fallback"])
                        with self.assertRaises(GraphConflict):
                            await driver.verify_fallback_preparation(position.identity, decision)
                        self.assertEqual(fixture.f.runtime.fallback_attempts, [])
                    finally:
                        stopped = await driver.stop_and_drain(timeout=5)
                        self.assertTrue(stopped.driver_stopped and stopped.writers_stopped)
            finally:
                fixture.f.runtime.close()
            self.assertEqual(rows(business, ("receipts",)), before_business)
            self.assertEqual(rows(root / "checkpoints.sqlite3", ("checkpoints", "writes")), before_graph)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--preparation-worker":
        asyncio.run(preparation_worker(sys.argv[2]))
    else:
        unittest.main()
