"""Actual accepted successor survives death before its graph result is saved."""

import asyncio
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback
import unittest
from unittest.mock import patch

from contracts.model_attempt_v1 import decode_attempt_document
from devflow.agent.adopted_successor_run import compile_compaction_adopted_run_graph
from devflow.agent.dispatch import require_dispatch_position
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import decode_graph_document, encode_graph_document
from devflow.context.builder import canonical_bytes
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime.compaction_adoption_records import load_adoption_record
from devflow.agent.ports import ModelRoleRequest
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.runs.graph import GraphPosition
from tests.agent import test_compaction_adoption_durability as support


async def result_worker(parent):
    temporary_directory = tempfile.TemporaryDirectory
    fixture = support._ChildFixture()
    with patch("tests.runtime.support.tempfile.TemporaryDirectory",
               side_effect=lambda *, dir: temporary_directory(dir=parent)):
        fixture.setUp()
    await fixture.asyncSetUp()
    adopted = await fixture.adopted()
    await fixture.at_child("request_once")
    position = fixture.position
    checkpoint_path = Path(fixture.saver.store_path)
    checkpoints = support.table_facts(checkpoint_path)
    original = fixture.runtime.request_model_once

    async def committed(identity, step):
        outcome = await original(identity, step)
        fixture.assertEqual(outcome.kind, "accepted")
        fixture.assertEqual(require_dispatch_position(identity), position)
        fixture.assertEqual([role for role, _ in fixture.requests], ["compactor", "planner"])
        fixture.assertEqual([item.closes for item in fixture.transports], [1, 1])
        fixture.assertEqual(support.table_facts(checkpoint_path), checkpoints)
        with fixture.db.snapshot() as connection:
            segments = connection.execute("SELECT id FROM graph_segments WHERE run_id=? AND status='reserved'",
                                          (identity.run_id,)).fetchall()
            fixture.assertEqual(len(segments), 1)
        print(json.dumps({"phase": "successor_accepted_before_checkpoint", "root": str(fixture.root),
            "checkpoint_path": str(checkpoint_path), "position": encode_graph_document(position).decode(),
            "request": asdict(fixture.successor.request), "outcome": asdict(outcome),
            "adoption_sha256": sha256(canonical_bytes(asdict(adopted))).hexdigest(),
            "segment_id": segments[0][0], "business": support.table_facts(fixture.root / "business.sqlite3"),
            "checkpoints": checkpoints, "artifacts": support.artifact_facts(fixture.root / "artifacts"),
            "accounting": fixture.accounting(), "requests": len(fixture.requests),
            "closes": [item.closes for item in fixture.transports]}), flush=True)
        await asyncio.Event().wait()
        raise AssertionError("The parent must terminate the original result owner")

    with patch.object(fixture.runtime, "request_model_once", side_effect=committed):
        await fixture.next_segment()


class SuccessorResultDurabilityTests(unittest.IsolatedAsyncioTestCase):
    async def test_accepted_response_survives_death_without_forging_settled_graph(self):
        asyncio.get_running_loop().slow_callback_duration = 10
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = Path(__file__).resolve().parents[2]
            environment = os.environ.copy()
            environment["PYTHONPATH"] = os.pathsep.join((str(repository / "backend" / "src"), str(repository)))
            process = await asyncio.create_subprocess_exec(sys.executable, "-m", __name__, "--result-worker",
                str(root), cwd=repository, env=environment, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, limit=1024 * 1024,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            errors = asyncio.create_task(process.stderr.read())
            try:
                line = await asyncio.wait_for(process.stdout.readline(), 300)
                if not line:
                    await asyncio.wait_for(process.wait(), 10)
                    self.fail("Original successor worker failed: " + (await errors).decode(errors="replace"))
                evidence = json.loads(line)
                self.assertEqual(evidence["phase"], "successor_accepted_before_checkpoint")
                self.assertIsNone(process.returncode)
            finally:
                if process.returncode is None:
                    process.kill()
                await asyncio.wait_for(process.wait(), 15)
                diagnostic = (await asyncio.wait_for(errors, 15)).decode(errors="replace")
            self.assertNotEqual(process.returncode, 0, diagnostic)
            original_root = Path(evidence["root"]).resolve()
            checkpoint_path = Path(evidence["checkpoint_path"]).resolve()
            self.assertTrue(original_root.is_relative_to(root.resolve()))
            self.assertTrue(checkpoint_path.is_relative_to(original_root))
            self.assertEqual((evidence["requests"], evidence["closes"]), (2, [1, 1]))
            self.assertEqual(evidence["accounting"]["consumed"]["logical_steps"], 2)
            position = decode_graph_document(evidence["position"].encode(), expected_type=GraphPosition)
            request = ModelRoleRequest(**evidence["request"])
            database = SqliteDatabase(original_root / "business.sqlite3")
            with DataDirectoryLease(original_root):
                with database.transaction() as tx:
                    adopted = load_adoption_record(tx, position.identity, request)
                    self.assertIsNotNone(adopted)
                    self.assertEqual(sha256(canonical_bytes(asdict(adopted))).hexdigest(), evidence["adoption_sha256"])
                    step = adopted.proof.link.preparation.step
                    row = tx.execute("SELECT * FROM model_steps WHERE id=?", (step.model_step_id,)).fetchone()
                    self.assertEqual((row["status"], row["current_attempt_id"], row["accepted_attempt_id"], row["response_ref"]),
                        ("completed", None, evidence["outcome"]["attempt_id"], evidence["outcome"]["response_ref"]))
                    attempts = tx.execute("SELECT * FROM model_attempts WHERE model_step_id=?", (step.model_step_id,)).fetchall()
                    self.assertEqual(len(attempts), 1)
                    attempt = attempts[0]
                    original = decode_attempt_document("ModelAttemptRequest", attempt["request"].encode())
                    result = decode_attempt_document("ModelAttemptResult", attempt["result"].encode(), request=original)
                    self.assertEqual((attempt["status"], attempt["charged_tokens"], attempt["measurement_quality"]),
                                     ("completed", 20, "measured"))
                    self.assertTrue(result["response_complete"])
                    self.assertIsNotNone(attempt["local_finished_at"])
                    retirement = tx.execute("SELECT * FROM model_retirements WHERE id=?",
                                            (attempt["local_retirement_ref"],)).fetchone()
                    self.assertIsNotNone(retirement)
                    self.assertEqual(retirement["attempt_id"], attempt["id"])
                    segment = tx.execute("SELECT * FROM graph_segments WHERE id=?", (evidence["segment_id"],)).fetchone()
                    self.assertEqual(segment["status"], "reserved")
                    self.assertIsNone(segment["drain"])
                    self.assertIsNotNone(tx.execute("SELECT 1 FROM workspace_claims WHERE run_id=?",
                                                    (position.identity.run_id,)).fetchone())
                    self.assertIsNone(tx.execute("SELECT 1 FROM role_candidates WHERE model_step_id=?",
                                                 (step.model_step_id,)).fetchone())
                    account = tx.execute("SELECT * FROM budget_accounts WHERE run_id=?", (position.identity.run_id,)).fetchone()
                    self.assertEqual((account["model_attempts"], account["consumed_tokens"], account["reserved_tokens"]), (2, 40, 0))
                    artifact = tx.execute("SELECT * FROM artifacts WHERE id=?", (attempt["response_ref"],)).fetchone()
                    reference = ArtifactRef(artifact["id"], artifact["content_hash"], artifact["size"], artifact["classification"])
                store = LocalArtifactStore(original_root / "artifacts", SqliteArtifactRegistry(database))
                response = store.read_internal(reference, run_id=position.identity.run_id)
                self.assertEqual((len(response), sha256(response).hexdigest()), (reference.size_bytes, reference.sha256))
                runtime = support._ReadOnlyRuntime()
                async with open_checkpoint_store(checkpoint_path) as saver:
                    graph = compile_compaction_adopted_run_graph(runtime, saver, logical_runtime=runtime,
                        retry_resolver=runtime, compaction_runtime=runtime, successor_runtime=runtime,
                        adoption_runtime=runtime, max_tool_calls=1)
                    reader = DurableGraphAdapter(graph, saver, position.identity)
                    try:
                        self.assertEqual(await reader.inspect(), position)
                    finally:
                        drained = await reader.stop_and_drain(timeout=5)
                        self.assertTrue(drained.driver_stopped and drained.writers_stopped)
                    facts = await reader.inspect_stopped_boundary(position)
                    self.assertEqual(facts.position, position)
                    self.assertEqual(position.tasks[-1].node, "request_once")
                    with self.assertRaises(GraphConflict):
                        await reader.verify_successor_step(position.identity, adopted.proof.link)
                    self.assertEqual(runtime.calls, [])
                self.assertEqual(support.table_facts(database.path), evidence["business"])
                self.assertEqual(support.table_facts(checkpoint_path), evidence["checkpoints"])
                self.assertEqual(support.artifact_facts(original_root / "artifacts"), evidence["artifacts"])


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--result-worker":
        try:
            from langchain_openai import ChatOpenAI
            asyncio.run(result_worker(Path(sys.argv[2])))
        except BaseException:
            traceback.print_exc()
            sys.stderr.flush()
            os._exit(1)
    else:
        unittest.main()
