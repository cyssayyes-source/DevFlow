"""Index assembly policy and real artifact UoW; actual engines are opt-in below."""

import asyncio
from dataclasses import asdict, replace
from hashlib import sha256
import os
from pathlib import Path
from time import monotonic
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from contracts.validation import ContractError
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.local_index_service import LocalIndexService
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactAccessDenied
from devflow.application.runs.graph import GraphIdentity
from devflow.workspaces.models import FileIdentity, FileObservation, FileSnapshot, WorkspaceError
from devflow.tools.executor import ExecutionControl
from devflow.tools.index_queries import IndexWorkspace, SemanticProfile
from devflow.tools.local_embeddings import SemanticSearchSettings
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_runs


NOW = "2026-12-08T00:00:00Z"


class MemoryWorkspace:
    def __init__(self):
        self.contents = {"one.py": b"def first(): return 1\n", "two.py": b"def second(): return 2\n"}
        self.reads = []

    def inspect_file(self, path):
        self.reads.append(path)
        raw = self.contents[path]
        return FileObservation(FileSnapshot(path, FileIdentity(1, 2), FileIdentity(3, 4), FileIdentity(5, 6),
            True, sha256(raw).hexdigest(), len(raw)), raw)


class PreparedIndex:
    profile = SemanticProfile("1" * 64, "2" * 64, "3" * 64)
    revision = "revision-one"

    def __init__(self):
        self.closed = False

    def snapshot(self):
        return b"trusted-test-index"

    def close(self):
        self.closed = True


class LocalIndexServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        original = test_runs.RunCreationTests("test_creation_commits_message_input_config_events_and_receipt")
        original.addCleanup = self.addCleanup
        original.setUp()
        self.db, self.root = original.db, original.root
        self.run = original.create()
        self.identity = GraphIdentity(self.run["id"], "thread-one", 1, "index-test-v1", 1)
        self.index_workspace = IndexWorkspace("workspace", "f" * 64, FileIdentity(1, 2))
        blobs = self.root / "index-artifacts"
        blobs.mkdir()
        self.store = LocalArtifactStore(blobs, SqliteArtifactRegistry(self.db))
        self.service = LocalIndexService(self.db, self.store)
        self.workspace = MemoryWorkspace()
        self.control = ExecutionControl(monotonic() + 30, lambda: False)
        self.model = SimpleNamespace(profile_sha256="a" * 64, directory=Path("C:/model"))
        self.index = PreparedIndex()
        self.authorized = 0

    def configure(self):
        with patch.object(SemanticSearchSettings, "create_embeddings", return_value=self.model):
            return self.service.configure(SemanticSearchSettings(True, "C:/model"))

    def authorize(self):
        self.authorized += 1

    async def prepare(self, **changes):
        arguments = dict(paths=("one.py", "two.py"), scope=".", access_guard=lambda path, op: True,
            control=self.control, authorize=self.authorize)
        arguments.update(changes)
        with patch("devflow.runtime.local_index_service.LocalSemanticIndex.build", AsyncMock(return_value=self.index)):
            return await self.service.prepare_build(self.identity, "original-call", self.workspace,
                self.index_workspace, **arguments)

    async def test_default_disabled_never_touches_model_or_sources(self):
        with patch("devflow.runtime.local_index_service.LocalEmbeddings", side_effect=AssertionError("No implicit model")):
            status = self.service.status()
            self.assertEqual((status["enabled"], status["model_ready"]), (False, False))
            self.service.configure(SemanticSearchSettings(False, "C:/missing"))
            with self.assertRaisesRegex(AdmissionDenied, "INDEX_DISABLED"):
                await self.prepare()
        self.assertEqual((self.workspace.reads, self.authorized), ([], 0))

    def test_enable_intent_and_readiness_are_separate(self):
        status = self.service.configure(SemanticSearchSettings(True, None))
        self.assertEqual((status["enabled"], status["model_ready"], status["model_error_code"]),
            (True, False, "INDEX_MODEL_NOT_READY"))
        self.assertGreater(status["provisioning"]["download_size_bytes"], 250_000_000)
        self.assertTrue(status["provisioning"]["download_requires_confirmation"])
        self.assertFalse(status["provisioning"]["runtime_network"])

    async def test_build_stages_two_original_artifacts_and_commit_controls_visibility(self):
        self.configure()
        prepared = await self.prepare()
        self.assertTrue(self.index.closed)
        self.assertEqual(self.workspace.reads, ["one.py", "two.py", "one.py", "two.py"])
        self.assertGreaterEqual(self.authorized, 3)
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_internal(prepared.record.snapshot_ref, run_id=self.identity.run_id)
        checked = []
        with self.db.transaction() as tx:
            result = self.service.register(tx, prepared, recheck=lambda current: checked.append(current), created_at=NOW)
            self.assertEqual(result, prepared.record)
        self.assertEqual(len(checked), 1)
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_internal(prepared.record.snapshot_ref, run_id=self.identity.run_id)
        with self.db.transaction() as tx:
            self.service.register(tx, prepared, recheck=lambda current: None, created_at=NOW)
            tx.commit()
        self.assertEqual(self.store.read_internal(prepared.record.snapshot_ref, run_id=self.identity.run_id), b"trusted-test-index")
        self.assertIn(b'"coverage":"explicit-paths"', self.store.read_internal(prepared.record.manifest_ref, run_id=self.identity.run_id))

    async def test_sensitive_ignored_duplicate_or_foreign_scope_never_enters_engine(self):
        self.configure()
        for paths, guard, code in (((".env",), lambda path, op: True, "FILE_ACCESS_DENIED"),
                (("one.py",), lambda path, op: path != "one.py", "FILE_ACCESS_DENIED"),
                (("one.py", "ONE.py"), lambda path, op: True, "INDEX_SCOPE_INVALID")):
            with self.subTest(paths=paths):
                with self.assertRaises((AdmissionDenied, WorkspaceError)) as failure:
                    await self.prepare(paths=paths, access_guard=guard)
                self.assertEqual(failure.exception.code, code)
        with self.assertRaisesRegex(WorkspaceError, "Index source is outside"):
            await self.prepare(scope="src")
        self.assertEqual(self.workspace.reads, [])

    async def test_source_changed_during_build_rejects_before_publication(self):
        self.configure()

        async def build(*args, **kwargs):
            self.workspace.contents["one.py"] = b"# changed by another writer\n"
            return self.index

        with patch("devflow.runtime.local_index_service.LocalSemanticIndex.build", build):
            with self.assertRaisesRegex(WorkspaceError, "changed before cache publication"):
                await self.service.prepare_build(self.identity, "call", self.workspace, self.index_workspace,
                    paths=("one.py",), scope=".", access_guard=lambda path, op: True,
                    control=self.control, authorize=self.authorize)
        self.assertTrue(self.index.closed)
        self.assertEqual(list((self.root / "index-artifacts").iterdir()), [])

    async def test_configuration_or_authority_change_prevents_registration(self):
        self.configure()
        prepared = await self.prepare()
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "Original call is revoked"):
                self.service.register(tx, prepared, recheck=lambda current: (_ for _ in ()).throw(
                    AdmissionDenied("Original call is revoked")), created_at=NOW)
        self.service.configure(SemanticSearchSettings(False, None))
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "INDEX_CONFIGURATION_CHANGED"):
                self.service.register(tx, prepared, recheck=lambda current: None, created_at=NOW)
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM artifacts WHERE kind LIKE 'local_index_%'").fetchone()[0], 0)

    async def test_forged_preparation_and_unregistered_restore_refuse(self):
        self.configure()
        prepared = await self.prepare()
        with self.db.transaction() as tx:
            with self.assertRaisesRegex(AdmissionDenied, "INDEX_PREFLIGHT_REQUIRED"):
                self.service.register(tx, replace(prepared, record=replace(prepared.record, call_id="foreign")),
                    recheck=lambda current: None, created_at=NOW)
        with self.assertRaises(ArtifactAccessDenied):
            self.service.query_tools(self.identity.run_id, self.workspace, self.index_workspace,
                record=prepared.record, access_guard=lambda path, op: True, control=self.control)

    async def test_query_without_snapshot_never_builds_and_returns_not_ready(self):
        with patch("devflow.runtime.local_index_service.LocalSemanticIndex.build", side_effect=AssertionError("No rebuild")):
            tools = self.service.query_tools(self.identity.run_id, self.workspace, self.index_workspace,
                access_guard=lambda path, op: True, control=self.control)
            with self.assertRaisesRegex(WorkspaceError, "verified existing vector index"):
                await tools.semantic_search({"query": "find a record", "scope": ".", "top_k": 3}, self.control)

    async def test_disable_fences_already_restored_query_before_engine_dispatch(self):
        self.configure()
        prepared = await self.prepare()
        with self.db.transaction() as tx:
            self.service.register(tx, prepared, recheck=lambda current: None, created_at=NOW)
            tx.commit()
        with patch("devflow.runtime.local_index_service.LocalSemanticIndex.restore", return_value=self.index):
            tools = self.service.query_tools(self.identity.run_id, self.workspace, self.index_workspace,
                record=prepared.record, access_guard=lambda path, op: True, control=self.control,
                max_total_read_bytes=8 * 1024 * 1024, max_result_bytes=12000)
        self.service.configure(SemanticSearchSettings(False, None))
        with self.assertRaisesRegex(AdmissionDenied, "INDEX_CONFIGURATION_CHANGED"):
            await tools.semantic_search({"query": "find a record", "scope": ".", "top_k": 1}, self.control)

    async def test_cancellation_joins_original_source_reader_before_returning(self):
        self.configure()
        entered, release = threading.Event(), threading.Event()
        inspect = self.workspace.inspect_file

        def blocked(path):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Original reader was not released")
            return inspect(path)

        with patch.object(self.workspace, "inspect_file", blocked):
            task = asyncio.create_task(self.prepare())
            async with asyncio.timeout(5):
                while not entered.is_set():
                    await asyncio.sleep(.01)
            task.cancel()
            await asyncio.sleep(.02)
            self.assertFalse(task.done())
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(list((self.root / "index-artifacts").iterdir()), [])


def actual_suite():
    """Explicit optional-engine acceptance; default unittest discovery stays offline."""
    class ActualLocalIndexTests(LocalIndexServiceTests):
        async def test_actual_build_commit_restore_and_changed_source(self):
            model_path = os.environ["DEVFLOW_TEST_MODEL_PATH"]
            repo = self.root / "actual-repo"
            repo.mkdir()
            (repo / "one.py").write_bytes(b'def save_record(db):\n    """Save the customer record to the database."""\n    db.commit()\n')
            (repo / "two.py").write_bytes(b'def triangle_area(base, height):\n    return base * height / 2\n')
            workspace = WindowsWorkspace(repo)
            identity = IndexWorkspace("workspace", "e" * 64, workspace.root_identity)
            status = self.service.configure(SemanticSearchSettings(True, model_path))
            self.assertTrue(status["model_ready"])
            control = ExecutionControl(monotonic() + 90, lambda: False)
            prepared = await self.service.prepare_build(self.identity, "actual-build", workspace, identity,
                paths=("one.py", "two.py"), scope=".", access_guard=lambda path, op: True,
                control=control, authorize=self.authorize)
            with self.db.transaction() as tx:
                self.service.register(tx, prepared, recheck=lambda current: None, created_at=NOW)
                tx.commit()
            tools = self.service.query_tools(self.identity.run_id, workspace, identity, record=prepared.record,
                access_guard=lambda path, op: True, control=control, symbols=True)
            query = {"query": "save customer database record", "scope": ".", "top_k": 2}
            result = await tools.semantic_search(query, control)
            self.assertEqual(result.data["matches"][0]["path"], "one.py")
            symbols = await tools.get_symbols({"path": "one.py", "language": "python",
                "symbol_kinds": ["function"], "max_symbols": 10}, control)
            self.assertEqual(symbols.data["symbols"][0]["name"], "save_record")
            (repo / "one.py").write_bytes(b"# changed after indexing\n")
            changed = await tools.semantic_search(query, control)
            self.assertNotIn("one.py", [hit["path"] for hit in changed.data["matches"]])
            self.assertGreater(changed.data["coverage"]["stale_hits"], 0)
    return unittest.TestSuite((ActualLocalIndexTests("test_actual_build_commit_restore_and_changed_source"),))


if __name__ == "__main__":
    unittest.main()
