"""Explicit real-model suite over the original native-authorized Gateway."""

from dataclasses import asdict
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from devflow.runtime.local_index_bindings import LocalIndexBuildJob
from devflow.runtime.local_index_catalog import LocalIndexCatalog
from devflow.runtime.local_index_progress import build_progress
from devflow.runtime.local_index_runtime import LocalIndexRuntime
from devflow.runtime.local_index_service import LocalIndexService
from devflow.runtime.observation_gateway import ObservationGateway
from devflow.application.common.errors import AdmissionDenied
from devflow.tools.local_embeddings import SemanticSearchSettings
from tests.integration import test_observation_gateway as fixtures


def actual_suite():
    class ActualIndexGatewayTests(unittest.IsolatedAsyncioTestCase):
        async def test_build_parse_search_original_receipt_and_replay(self):
            original = fixtures.ObservationGatewayTests("test_real_confirmation_reservation_result_replay_and_cursor")
            original.addCleanup, original.addAsyncCleanup = self.addCleanup, self.addAsyncCleanup
            original.enterAsyncContext = self.enterAsyncContext

            def manager(database, store):
                catalog = LocalIndexCatalog(database, store)
                self.service = LocalIndexService(database, store)
                self.runtime = LocalIndexRuntime(self.service)
                self.installed = catalog.install(self.runtime.context, created_at="2026-12-08T00:00:00Z")
                with database.transaction() as tx:
                    for name in ("parse_symbols", "semantic_search"):
                        catalog.metadata.set_availability(tx, self.installed.tools[name], expected_revision=1,
                            status="enabled", evidence_ref=self.installed.snapshot["manifest_ref"],
                            occurred_at="2026-12-08T00:00:00Z")
                    tx.commit()
                self.runtime.select_build_tool(self.installed.tools["build_index"])
                catalog.install = lambda **kwargs: SimpleNamespace(snapshot=self.installed.snapshot,
                    bindings=self.installed.bindings, tools={"native.list_directory": self.installed.tools["build_index"]})
                return catalog

            with patch.object(fixtures, "NativeObservationCatalog", manager):
                await original.asyncSetUp()
            status = self.service.configure(SemanticSearchSettings(True, os.environ["DEVFLOW_TEST_MODEL_PATH"]))
            self.assertTrue(status["model_ready"], status)
            (original.repo / "one.py").write_bytes(b"def invoice_total(invoice):\n    return sum(invoice)\n")
            original.observations = ObservationGateway(original.scheduler, original.runs, original.manager.metadata,
                original.store, bindings=self.installed.bindings, index_runtime=self.runtime,
                index_build=LocalIndexBuildJob(self.runtime.context, service=self.service),
                index_build_tool=self.installed.tools["build_index"])
            original.gateway = original.make_gateway()

            def prepare(operation, call_id, arguments):
                return original.gateway.prepare(original.identity, call_id, self.installed.tools[operation], arguments,
                    based_input_seq=0, context_revision=0, source_ref=asdict(original.source.reference))

            prepared = prepare("build_index", "original_index", {"paths": ["one.py"], "scope": ".", "max_files": 1})
            first = await original.gateway.execute(prepared)
            self.assertEqual((first.status, first.adopted), ("succeeded", True), first)
            with patch.object(self.service, "prepare_build", side_effect=AssertionError("No build on receipt replay")):
                self.assertEqual(await original.gateway.execute(prepared), first)
            record = original.result_data(first)["index"]
            parsed = await original.gateway.execute(prepare("parse_symbols", "original_symbols", {
                "path": "one.py", "language": "python", "symbol_kinds": ["function"], "max_symbols": 10}))
            self.assertEqual(parsed.status, "succeeded", parsed)
            self.assertEqual(original.result_data(parsed)["symbols"][0]["name"], "invoice_total")
            searched = await original.gateway.execute(prepare("semantic_search", "original_search", {
                "query": "compute invoice total", "scope": ".", "top_k": 1}))
            self.assertEqual((searched.status, searched.adopted), ("succeeded", True), searched)
            data = original.result_data(searched)
            self.assertEqual(data["matches"][0]["path"], "one.py")
            self.assertFalse(data["coverage"]["complete"])
            with original.db.snapshot() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 3)
                self.assertEqual(db.execute("SELECT count(*) FROM tool_observations WHERE adopted=1").fetchone()[0], 3)
                self.assertEqual(db.execute("SELECT count(*) FROM artifacts WHERE kind IN "
                    "('local_index_snapshot','local_index_manifest')").fetchone()[0], 2)
                self.assertEqual(db.execute("SELECT count(*) FROM workspace_claims").fetchone()[0], 1)
                for ref in (record["snapshot_ref"], record["manifest_ref"]):
                    self.assertEqual(db.execute("SELECT run_id FROM artifacts WHERE id=?", (ref["artifact_id"],)).fetchone()[0], original.identity.run_id)
            original.gateway.signal_stop(original.identity)
            self.assertTrue(await original.gateway.drain_run(original.identity))
    return unittest.TestSuite([ActualIndexGatewayTests("test_build_parse_search_original_receipt_and_replay")])


class IndexBuildProgressTests(unittest.TestCase):
    def test_receipt_identity_does_not_inflate_progress_but_original_sources_do(self):
        from devflow.application.runs.graph import GraphIdentity

        identity = GraphIdentity("run", "thread", 1, "graph", 1)
        reference = lambda key: {"artifact_id": key, "sha256": "a" * 64, "size_bytes": 1, "classification": "restricted_raw"}

        def result(call_id):
            record = {"identity": asdict(identity), "call_id": call_id, "snapshot_ref": reference("snapshot_" + call_id),
                "manifest_ref": reference("manifest_" + call_id), "revision": call_id, "scope": ".", "indexed_files": 1,
                "configuration_revision": 1}
            data = {"data": {"index": record}, "error_code": None}
            evidence = {"identity": asdict(identity), "call_id": call_id, "coverage": "explicit-paths", "atomic_snapshot": False}
            manifest = {"version": "local-index.v1", **{key: item for key, item in record.items() if key != "manifest_ref" and key != "indexed_files"},
                "workspace": {"workspace_id": "workspace"}, "profile": {"embedding": "pinned"},
                "sources": [{"path": "one.py", "sha256": "original"}], "coverage": "explicit-paths", "atomic_snapshot": False}
            return data, evidence, manifest

        one, evidence, manifest = result("one")
        first = build_progress(identity, "one", one, evidence, read=lambda ref: manifest)
        two, evidence, manifest = result("two")
        self.assertEqual(build_progress(identity, "two", two, evidence, read=lambda ref: manifest), first)
        manifest["sources"][0]["sha256"] = "changed"
        self.assertNotEqual(build_progress(identity, "two", two, evidence, read=lambda ref: manifest), first)
        manifest["call_id"] = "foreign"
        with self.assertRaises(AdmissionDenied):
            build_progress(identity, "two", two, evidence, read=lambda ref: manifest)


def actual_progress_suite():
    from tests.runtime.test_tool_progress import ToolProgressTests
    from devflow.runtime.tools import ReadOnlyToolGateway

    class ActualIndexProgressTests(ToolProgressTests):
        def setUp(self):
            def manager(database, store):
                catalog = LocalIndexCatalog(database, store)
                self.index_service = LocalIndexService(database, store)
                self.index_runtime = LocalIndexRuntime(self.index_service)
                self.indexed = catalog.install(self.index_runtime.context, created_at="2026-12-09T00:00:00Z")
                with database.transaction() as tx:
                    for name in ("parse_symbols", "semantic_search"):
                        catalog.metadata.set_availability(tx, self.indexed.tools[name], expected_revision=1,
                            status="enabled", evidence_ref=self.indexed.snapshot["manifest_ref"],
                            occurred_at="2026-12-09T00:00:00Z")
                    tx.commit()
                self.index_runtime.select_build_tool(self.indexed.tools["build_index"])
                catalog.install = lambda **kwargs: SimpleNamespace(snapshot=self.indexed.snapshot,
                    bindings=(), tools={"read_file": self.indexed.tools["build_index"]})
                return catalog

            with patch("tests.integration.test_readonly_gateway.NativeReadCatalog", manager):
                super().setUp()
            f = self.fixture
            (f.repo / "invoice.py").write_bytes(b"def invoice_total(invoice):\n    return sum(invoice)\n")
            self.assertTrue(self.index_service.configure(SemanticSearchSettings(
                True, os.environ["DEVFLOW_TEST_MODEL_PATH"]))["model_ready"])
            f.provider_name = "build_index"
            f.arguments = {"paths": ["invoice.py"], "scope": ".", "max_files": 1}

        def bind_cycle(self):
            f = self.fixture
            observations = ObservationGateway(f.scheduler, f.runs, f.manager.metadata, f.store,
                bindings=self.indexed.bindings, index_runtime=self.index_runtime,
                index_build=LocalIndexBuildJob(self.index_runtime.context, service=self.index_service),
                index_build_tool=self.indexed.tools["build_index"])

            def gateway(*args, **kwargs):
                return ReadOnlyToolGateway(*args, **kwargs, observations=observations)

            with patch("tests.runtime.test_tool_cycle.ReadOnlyToolGateway", gateway):
                super().bind_cycle()

        async def test_original_agent_group_consumes_registered_build_and_search(self):
            call = await self.setup_progress()
            f = self.fixture
            evidence = await self.complete(call)
            progress = await self.ledger.observation_progress(f.identity, self.group.group_ref, evidence)
            self.assertEqual(len(progress.evidence_digest), 64)
            result = self.gateway.result(f.identity, self.call_id)
            with self.cycle.progress_prepare(f.identity, self.group.group_ref, evidence), \
                    patch.object(f.store, "read_internal", side_effect=AssertionError("DB-only semantic check")), \
                    f.db.transaction() as tx:
                mapping = self.cycle._mapping(tx, f.identity, self.group, self.call_id)
                semantic = self.cycle._semantic_result(tx, f.identity, mapping, {
                    "kind": "result", "status": result.status, "adopted": result.adopted, "result": result.result})
            self.assertEqual(semantic["data"]["data"]["sources"][0]["path"], "invoice.py")
            self.assertNotIn("revision", semantic["data"]["data"])
            self.assertNotIn("call_id", semantic["evidence"])
            f.provider_name, f.provider_call_id = "semantic_search", "original_semantic_search"
            f.tool = self.indexed.tools["semantic_search"]
            f.arguments = {"query": "compute invoice total", "scope": ".", "top_k": 1}
            self.decision = await f.adopt_role("actor", {}, "explain")
            self.group = await self.cycle.load_tool_group(f.identity, self.decision.group_ref)
            self.call_id = self.group.call_ids[0]
            call = await self.cycle.inspect_tool_call(f.identity, self.group, self.call_id)
            searched = await self.complete(call)
            self.assertEqual(len((await self.ledger.observation_progress(
                f.identity, self.group.group_ref, searched)).evidence_digest), 64)
            result = self.gateway.result(f.identity, self.call_id)
            with patch.object(self.gateway._observations, "observe_async", side_effect=AssertionError("No replay dispatch")):
                self.assertEqual(await self.cycle.execute_tool_once(f.identity, self.group, call),
                    await self.cycle.execute_tool_once(f.identity, self.group, call))
            self.assertTrue(result.adopted)
            self.gateway.signal_stop(f.identity)
            self.assertTrue(await self.gateway.drain_run(f.identity))

    return unittest.TestSuite([ActualIndexProgressTests("test_original_agent_group_consumes_registered_build_and_search")])
