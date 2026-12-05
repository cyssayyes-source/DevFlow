"""A Gateway, business SQLite, real Windows handles and shared artifact store."""

import asyncio
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import CatalogArtifactManagement, SqliteCatalogArtifactRegistry
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.health import HealthGate
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.artifacts import ArtifactRef
from devflow.runtime.ports.credentials import ProviderBinding
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import NativeReadBinding, ReadOnlyToolGateway
from devflow.tools.readonly import ReadOnlyTools
from devflow.tools.validation import canonical_bytes, digest
from devflow.workspaces.service import WorkspaceRoot, WorkspaceService
from devflow.conversations.service import ConversationService


NOW = "2026-12-06T00:00:00Z"


class GatewayFixture:
    def setup_gateway(self, *, hooks=()):
        temporary = tempfile.TemporaryDirectory()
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
        self.manager = CatalogArtifactManagement(self.db, self.store, owner_id="catalog")
        self.evidence = self.catalog_put({"configured": True})
        self.tools, bindings = {}, []
        for operation in ("list_files", "read_file", "search_text"):
            arguments, output = self.schemas(operation)
            input_ref, output_ref = self.schema_ref(arguments), self.schema_ref(output)
            definition = {"tool_id": "native." + operation, "version": 1,
                          "origin": {"kind": "native", "handler_key": operation, "implementation_digest": "a" * 64},
                          "description_ref": self.evidence, "input_schema": input_ref, "output_schema": output_ref,
                          "required_capabilities": ["workspace_read"], "effect_profile_ref": self.evidence, "permission_profile_ref": self.evidence,
                          "recovery_class": "read_only", "verifier_profile_ref": None,
                          "execution_modes": ["controlled_local"], "cancellation": "cooperative",
                          "limits": {"timeout_ms": 5000, "max_argument_bytes": 4096, "max_result_bytes": 220000,
                                     "max_artifact_bytes": 1048576, "max_items": 100}}
            tool = {"tool_id": definition["tool_id"], "version": 1, "definition_digest": digest(definition),
                    "definition_ref": self.catalog_put(definition)}
            proof = self.manager.metadata.prepare_registration(tool)
            with self.db.transaction() as tx:
                self.manager.metadata.register(tx, proof, evidence_ref=self.evidence, created_at=NOW)
                self.manager.metadata.set_availability(tx, tool, expected_revision=1, status="enabled", evidence_ref=self.evidence, occurred_at=NOW)
                tx.commit()
            self.tools[operation] = tool
            bindings.append(NativeReadBinding(canonical_bytes(tool), operation, operation, "a" * 64))
        manifest = {"catalog_id": "native", "version": 1, "tools": list(self.tools.values())}
        catalog = {"catalog_id": "native", "version": 1, "catalog_digest": digest(manifest), "manifest_ref": self.catalog_put(manifest)}
        observe = lambda path: WorkspaceRoot(str(Path(path).absolute()), WindowsWorkspace(path).root_identity)
        workspace = WorkspaceService(self.db, observe_root=observe).create(name="workspace", root=str(self.repo))
        session = ConversationService(self.db).create_session(workspace_id=workspace["id"], title="session")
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
        self.bindings = tuple(bindings)
        self.gateway = ReadOnlyToolGateway(self.scheduler, self.runs, self.manager.metadata, self.store,
                                           bindings=self.bindings, hooks=hooks)

    def catalog_put(self, value):
        prepared = self.manager.prepare(canonical_bytes(value))
        with self.db.transaction() as tx:
            ref = self.manager.register(tx, prepared, created_at=NOW)
            tx.commit()
        return ref

    def schema_ref(self, value):
        ref = self.catalog_put(value)
        return {"schema_id": value["$id"], "sha256": ref["sha256"], "document_ref": ref}

    @staticmethod
    def schemas(operation):
        text = {"type": "string", "maxLength": 65536}
        count = {"type": "integer", "minimum": 1, "maximum": 100}
        obj = lambda fields: {"type": "object", "additionalProperties": False, "required": list(fields), "properties": fields}
        if operation == "read_file":
            arguments = obj({"path": text, "start_line": count, "max_lines": count})
            output = obj({"path": text, "start_line": count, "lines": {"type": "array", "maxItems": 100, "items": text}, "sha256": text, "encoding": text})
        elif operation == "list_files":
            arguments = obj({"path": text, "recursive": {"type": "boolean"}, "max_entries": count})
            arguments["properties"]["cursor"] = text
            output = obj({"entries": {"type": "array", "maxItems": 100, "items": obj({"path": text, "kind": text})}, "next_cursor": {"type": ["string", "null"], "maxLength": 65536}})
        else:
            arguments = obj({"path": text, "query": text, "case_sensitive": {"type": "boolean"}, "max_matches": count})
            output = obj({"matches": {"type": "array", "maxItems": 100, "items": obj({"path": text, "line": count, "text": text, "sha256": text})}})
        arguments["$id"], output["$id"] = "urn:test:" + operation + ":input", "urn:test:" + operation + ":output"
        return arguments, output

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
        self.assertEqual(data["lines"], ["first", "needle second"])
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
        page = loads(self.store.read_internal(ArtifactRef(**first.result["data_ref"]), run_id=self.run["id"]))
        self.assertIsInstance(page["next_cursor"], str)
        second = await self.gateway.execute(self.prepare("list_two", "list_files", {**arguments, "cursor": page["next_cursor"]}))
        self.assertEqual(second.status, "succeeded")
        last = loads(self.store.read_internal(ArtifactRef(**second.result["data_ref"]), run_id=self.run["id"]))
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
            self.assertNotIn(connection.execute("SELECT status FROM tool_calls").fetchone()[0], ("planned", "started"))


if __name__ == "__main__":
    unittest.main()
