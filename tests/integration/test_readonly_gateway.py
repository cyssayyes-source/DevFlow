"""A Gateway, business SQLite, real Windows handles and shared artifact store."""

import asyncio
from hashlib import sha256
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.health import HealthGate
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.credentials import ProviderBinding
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.readonly import ReadOnlyTools
from devflow.workspaces.models import FileIdentity, FileObservation, FileSnapshot, WorkspaceRoot
from tests.support.workspace_registration import workspace_registration_service
from tests.support.conversations import conversation_service


NOW = "2026-12-06T00:00:00Z"


class _FixtureWorkspace:
    """Single-file reader for ledger tests on hosts without Windows handles."""

    def __init__(self, directory):
        self.directory = directory
        root = directory.stat()
        self.root_identity = FileIdentity(root.st_dev, root.st_ino)

    def inspect_file(self, path):
        if path != "hello.txt":
            raise AssertionError(path)
        file = self.directory / path
        stat = file.stat()
        content = file.read_bytes()
        snapshot = FileSnapshot(path, self.root_identity, self.root_identity,
                                FileIdentity(stat.st_dev, stat.st_ino), True, sha256(content).hexdigest(), len(content))
        return FileObservation(snapshot, content)


class GatewayFixture:
    def setup_gateway(self, *, hooks=(), portable=False):
        temporary = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[2])
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.data, self.repo = base / "data", base / "repo"
        self.data.mkdir()
        self.repo.mkdir()
        (self.repo / "hello.txt").write_text("first\nneedle second\n", encoding="utf-8")
        (self.repo / ".env").write_text("TOP_SECRET=not-for-reading", encoding="utf-8")
        self.lease = DataDirectoryLease(self.data).__enter__()
        self.addCleanup(self.lease.close)
        self.db = SqliteDatabase(self.data / "business.sqlite3")
        self.db.initialize()
        (self.data / "artifacts").mkdir()
        self.artifacts = SqliteArtifactRegistry(self.db)
        self.store = LocalArtifactStore(self.data / "artifacts", self.artifacts,
                                        catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        self.manager = NativeReadCatalog(self.db, self.store)
        installed = self.manager.install(created_at=NOW)
        self.tools, self.bindings = installed.tools, installed.bindings
        catalog = installed.snapshot
        self.evidence = catalog["manifest_ref"]
        for tool in self.tools.values():
            with self.db.transaction() as tx:
                self.manager.metadata.set_availability(tx, tool, expected_revision=1, status="enabled", evidence_ref=self.evidence, occurred_at=NOW)
                tx.commit()
        factory = WindowsWorkspace
        root = str(self.repo)
        if portable and os.name != "nt":
            root = "C:/repo"

            def factory(path):
                self.assertEqual(path, root)
                return _FixtureWorkspace(self.repo)

        def observe(path):
            return WorkspaceRoot(path, factory(path).root_identity)

        workspace = workspace_registration_service(self.db, observe_root=observe).create(name="workspace", root=root)
        session = conversation_service(self.db).create_session(workspace_id=workspace["id"], title="session")
        binding = ProviderBinding("provider", 1, "openai", "openai.responses.v1", "https://example.invalid/v1", "credential")
        SqliteProviderConfigurations(self.db).register(binding, expected_version=None)
        self.runs = RunService(self.db, self.manager.metadata, observe_root=observe)
        request = {"text": "Read workspace", "execution_mode": "controlled_local", "model": {
            "provider_id": "openai", "model_id": "offline", "api_profile": "openai.responses.v1"},
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 10000,
                       "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60, "deadline_seconds": 600, "max_graph_steps": 30}}
        prepared = self.runs.prepare(session["id"], request, binding=binding, catalog=catalog,
                                     graph_version="gateway-v1", state_schema_version=1, capabilities=frozenset({"workspace_read"}))
        self.run = self.runs.create(session["id"], request, idempotency_key="create", prepared=prepared)
        self.health = HealthGate()
        self.health.finish_reconcile(0)
        self.scheduler = RunScheduler(self.db, self.health, self.lease, worker_id="worker")
        self.identity = self.scheduler.schedule(self.run["id"])
        self.source = self.store.publish_raw(self.run["id"], b'{"fixed_plan":"observe hello.txt"}')
        with self.db.transaction() as tx:
            self.artifacts.register(tx, self.source, kind="fixed_plan", created_at=NOW)
            tx.commit()
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store,
                                           bindings=self.bindings, hooks=hooks, workspace_factory=factory)

    def prepare(self, call_id="read", operation="read_file", arguments=None):
        return self.gateway.prepare(self.identity, call_id, self.tools[operation], arguments or {
            "path": "hello.txt", "start_line": 1, "max_lines": 20}, based_input_seq=0, context_revision=0,
            source_ref={"artifact_id": self.source.reference.artifact_id, "sha256": self.source.reference.sha256,
                        "size_bytes": self.source.reference.size_bytes, "classification": "restricted_raw"})


@unittest.skipUnless(os.name == "nt", "Windows native adapter required")
class ReadonlyGatewayIntegrationTests(GatewayFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.setup_gateway()

    async def test_real_read_has_committed_reservation_and_atomic_result_and_replay(self):
        prepared = self.prepare()
        original = ReadOnlyTools.read_file
        visits = []

        def observe(native, arguments):
            with self.db.snapshot() as connection:
                self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
            # A writer commits during actual file access: no UoW spans execution.
            with self.db.transaction() as tx:
                tx.execute("SELECT 1")
                tx.commit()
            visits.append(arguments)
            return original(native, arguments)

        with patch.object(ReadOnlyTools, "read_file", observe):
            result = await self.gateway.execute(prepared)
            self.assertTrue(result.adopted)
            self.assertEqual(result.status, "succeeded")
            self.assertEqual(await self.gateway.execute(prepared), result)
        self.assertEqual(len(visits), 1)
        data = loads(self.store.read_internal(ArtifactRef(**result.result["data_ref"]), run_id=self.run["id"]))
        self.assertIsNone(data["error_code"])
        self.assertEqual(data["data"]["lines"], ["first", "needle second"])
        with self.db.snapshot() as connection:
            events = [row[0] for row in connection.execute("SELECT type FROM run_events ORDER BY seq")]
        self.assertEqual(events[-3:], ["tool.planned", "tool.started", "tool.completed"])
        with self.db.snapshot() as connection:
            observation = connection.execute("SELECT * FROM tool_observations WHERE id=?", (result.observation_id,)).fetchone()
            self.assertEqual((observation["call_id"], observation["adopted"]), ("read", 1))
        self.assertNotIn("needle", self.store.read_projection(result.projection_ref, run_id=self.run["id"]).decode())

    async def test_real_two_page_list_keeps_cursor_and_validates_nullable_terminal(self):
        (self.repo / "second.txt").write_text("another file", encoding="utf-8")
        arguments = {"path": ".", "recursive": True, "max_entries": 1}
        first = await self.gateway.execute(self.prepare("list_one", "list_files", arguments))
        self.assertEqual(first.status, "succeeded")
        page = loads(self.store.read_internal(ArtifactRef(**first.result["data_ref"]), run_id=self.run["id"]))["data"]
        self.assertIsInstance(page["next_cursor"], str)
        second = await self.gateway.execute(self.prepare("list_two", "list_files", {**arguments, "cursor": page["next_cursor"]}))
        self.assertEqual(second.status, "succeeded")
        last = loads(self.store.read_internal(ArtifactRef(**second.result["data_ref"]), run_id=self.run["id"]))["data"]
        self.assertIsNone(last["next_cursor"])
        self.assertEqual({entry["path"] for entry in page["entries"] + last["entries"]}, {"hello.txt", "second.txt"})

    async def test_list_and_search_exclude_secret_paths(self):
        listed = await self.gateway.execute(self.prepare("list", "list_files", {"path": ".", "recursive": True, "max_entries": 100}))
        searched = await self.gateway.execute(self.prepare("search", "search_text", {"path": ".", "query": "needle", "case_sensitive": True, "max_matches": 100}))
        self.assertEqual((listed.status, searched.status), ("succeeded", "succeeded"))
        for result in (listed, searched):
            self.assertNotIn("TOP_SECRET", str(result))
        with self.assertRaisesRegex(AdmissionDenied, "FILE_ACCESS_DENIED"):
            self.prepare("secret", arguments={"path": ".env", "start_line": 1, "max_lines": 20})

    async def test_large_line_numbers_and_multibyte_result_limits(self):
        (self.repo / "hello.txt").write_text("plain\n" * 200 + "needle\n", encoding="utf-8")
        read = await self.gateway.execute(self.prepare("later_lines", arguments={
            "path": "hello.txt", "start_line": 201, "max_lines": 1}))
        self.assertEqual(read.status, "succeeded")
        body = loads(self.store.read_internal(ArtifactRef(**read.result["data_ref"]), run_id=self.run["id"]))
        self.assertEqual((body["data"]["start_line"], body["data"]["lines"]), (201, ["needle"]))
        searched = await self.gateway.execute(self.prepare("later_match", "search_text", {
            "path": "hello.txt", "query": "needle", "case_sensitive": True, "max_matches": 1}))
        self.assertEqual(searched.status, "succeeded")
        body = loads(self.store.read_internal(ArtifactRef(**searched.result["data_ref"]), run_id=self.run["id"]))
        self.assertEqual(body["data"]["matches"][0]["line"], 201)
        (self.repo / "hello.txt").write_text(("\u6d4b" * 65536 + "\n") * 2, encoding="utf-8")
        large = await self.gateway.execute(self.prepare("large"))
        self.assertEqual(large.status, "succeeded")
        self.assertTrue(large.result["truncated"])
        encoded = self.store.read_internal(ArtifactRef(**large.result["data_ref"]), run_id=self.run["id"])
        self.assertEqual(len(loads(encoded)["data"]["lines"]), 1)
        limit = self.manager.metadata.definition(self.tools["read_file"])["limits"]["max_result_bytes"]
        self.assertLessEqual(len(encoded), limit)

    async def test_revoke_after_prepare_denies_before_any_file_read(self):
        prepared = self.prepare()
        with self.db.transaction() as tx:
            self.manager.metadata.set_availability(tx, self.tools["read_file"], expected_revision=2,
                                                   status="revoked", evidence_ref=self.evidence, occurred_at=NOW)
            tx.commit()
        with patch.object(ReadOnlyTools, "read_file", side_effect=AssertionError("must not execute")):
            with self.assertRaisesRegex(AdmissionDenied, "TOOL_AVAILABILITY_CHANGED"):
                await self.gateway.execute(prepared)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)

    async def test_late_input_preserves_result_without_adopting_stale_observation(self):
        prepared = self.prepare()
        original = ReadOnlyTools.read_file

        def observe(native, arguments):
            observation = original(native, arguments)
            with self.db.transaction() as tx:
                tx.execute("UPDATE runs SET received_input_seq=1,context_revision=1 WHERE id=?", (self.run["id"],))
                tx.commit()
            return observation

        with patch.object(ReadOnlyTools, "read_file", observe):
            result = await self.gateway.execute(prepared)
        self.assertEqual(result.status, "succeeded")
        self.assertFalse(result.adopted)

    async def test_duplicate_cancellation_drains_read_thread_before_return(self):
        prepared = self.prepare()
        started, release = threading.Event(), threading.Event()
        original = ReadOnlyTools.read_file

        def observe(native, arguments):
            started.set()
            release.wait(3)
            return original(native, arguments)

        with patch.object(ReadOnlyTools, "read_file", observe):
            task = asyncio.create_task(self.gateway.execute(prepared))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 3))
                task.cancel()
                await asyncio.sleep(0)
                task.cancel()
                await asyncio.sleep(0)
                self.assertFalse(task.done())
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 5)
                self.assertTrue(await self.gateway.drain())
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT status FROM tool_calls").fetchone()[0], "cancelled")
        result = self.gateway.result(self.identity, "read")
        data = loads(self.store.read_internal(ArtifactRef(**result.result["data_ref"]), run_id=self.run["id"]))
        self.assertEqual(data, {"data": None, "error_code": "TOOL_CANCELLED"})


if __name__ == "__main__":
    unittest.main()
