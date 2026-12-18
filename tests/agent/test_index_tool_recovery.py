"""Original model ToolRef and real parser result survive a stopped graph reopen.

The trusted actor/source fixture is explicit. This is same-epoch consumption,
not process takeover, semantic indexing, or production Owner composition.
"""

from dataclasses import asdict, replace
from hashlib import sha256
import os
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION, LangChainTransport
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials
from devflow.runtime.local_index_catalog import LocalIndexCatalog
from devflow.runtime.local_index_runtime import LocalIndexRuntime
from devflow.runtime.local_index_service import LocalIndexService
from devflow.runtime.observation_gateway import ObservationGateway
from devflow.runtime.ports.agent import ToolCallState
from devflow.application.common.artifacts import ArtifactRef
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.local_embeddings import LocalEmbeddings
from devflow.tools.symbol_index import TreeSitterSymbols
from devflow.tools.validation import canonical_bytes, digest
from tests.agent.test_mapped_tool_recovery import MappedRecoveryFixture
from tests.integration.test_langchain_dispatch import _LangChainFixture


@unittest.skipUnless(os.name == "nt", "Actual Windows workspace required")
class IndexToolRecoveryTests(MappedRecoveryFixture, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        def manager(database, store):
            catalog = LocalIndexCatalog(database, store)
            self.index_service = LocalIndexService(database, store)
            self.index_runtime = LocalIndexRuntime(self.index_service)
            self.indexed = catalog.install(self.index_runtime.context, created_at="2026-12-09T00:00:00Z")
            self.index_runtime.select_build_tool(self.indexed.tools["build_index"])
            manifest = {"catalog_id": "b-parser-consumer", "version": 1,
                "tools": [self.indexed.tools["parse_symbols"]]}
            snapshot = {"catalog_id": manifest["catalog_id"], "version": 1,
                "catalog_digest": digest(manifest),
                "manifest_ref": catalog._publish(manifest, "2026-12-09T00:00:00Z")}
            # Reuse the registered Windows fixture; enable only the parser.
            catalog.install = lambda **kwargs: SimpleNamespace(snapshot=snapshot,
                bindings=(), tools={"read_file": self.indexed.tools["parse_symbols"]})
            return catalog

        with patch("tests.integration.test_readonly_gateway.NativeReadCatalog", manager):
            super().setUp()
        f = self.fixture
        self.source_bytes = b"def invoice_total(invoice):\n    return sum(invoice)\n"
        (f.repo / "invoice.py").write_bytes(self.source_bytes)
        f.provider_name = "parse_symbols"
        f.arguments = {"path": "invoice.py", "language": "python",
            "symbol_kinds": ["function"], "max_symbols": 10}
        f.profile = {**f.profile, "adapter_version": ADAPTER_VERSION}
        f.model = replace(f.model, profile=f.profile)
        f.credentials = BoundModelCredentials(f.binding, f.model, f.resolver)
        f.estimate_policy = replace(f.estimate_policy,
            profile_sha256=sha256(canonical_bytes(f.profile)).hexdigest())
        f.transport_type = LangChainTransport
        f.supplied_transport = _LangChainFixture.supplied_transport
        f.build_context = MethodType(_LangChainFixture.build_context, f)

    def bind_cycle(self):
        f = self.fixture
        observations = ObservationGateway(f.scheduler, f.runs, f.manager.metadata, f.store,
            bindings=self.indexed.bindings, index_runtime=self.index_runtime)

        def gateway(*args, **kwargs):
            return ReadOnlyToolGateway(*args, **kwargs, observations=observations)

        with patch("tests.runtime.test_tool_cycle.ReadOnlyToolGateway", gateway):
            super().bind_cycle()

    async def test_original_parser_result_reopens_without_parse_or_index_build(self):
        with (
            patch.object(self.index_service, "prepare_build", side_effect=AssertionError("No implicit build")),
            patch.object(LocalEmbeddings, "__init__", side_effect=AssertionError("No semantic model")),
        ):
            await self.consume_parser_result()

    async def consume_parser_result(self):
        await self.setup_cycle()
        self.sequence = 0
        f = self.fixture
        checkpoint = f.root / "parser_recovery.sqlite3"
        parse = TreeSitterSymbols.parse
        visits = []

        async def observed_parse(parser, request, control):
            with f.db.snapshot() as db:
                self.assertEqual(db.execute("SELECT status FROM tool_calls").fetchone()[0], "started")
            visits.append(request)
            return await parse(parser, request, control)

        async with open_checkpoint_store(checkpoint) as saver:
            coordinator = self.coordinator(saver)
            position = await self.execution_boundary(coordinator)
            snapshot = await self.driver.graph.aget_state(self.driver.config, subgraphs=True)
            call = ToolCallState(**snapshot.tasks[0].state.values["call_state"])
            with patch.object(TreeSitterSymbols, "parse", observed_parse):
                observed = await self.cycle.execute_tool_once(f.identity, self.group, call)
            self.assertEqual(observed.kind, "known")
            record = self.gateway.result(f.identity, self.call_id)
            self.assertEqual((record.status, record.adopted), ("succeeded", True))
            result = loads(f.store.read_internal(ArtifactRef(**record.result["data_ref"]), run_id=f.run["id"]))
            self.assertIsNone(result["error_code"])
            data = result["data"]
            self.assertEqual((data["path"], data["sha256"]), ("invoice.py", sha256(self.source_bytes).hexdigest()))
            self.assertEqual([item["name"] for item in data["symbols"]], ["invoice_total"])
            self.assertTrue(data["complete"])
            self.assertEqual(data["diagnostics"], [])
            self.assertEqual(await self.driver.inspect(), position)
            facts = self.facts()
            drain = await self.driver.stop_and_drain(timeout=5)
            self.assertTrue(drain.driver_stopped and drain.writers_stopped)
            self.assertEqual((drain.pending_writes, drain.write_failures), (0, 0))

        self.gateway.signal_stop(f.identity)
        self.assertTrue(await self.gateway.drain_run(f.identity))
        original_gateway = self.gateway
        self.roles = f.role_service()
        self.bind_cycle()
        with (
            patch.object(ReadOnlyToolGateway, "prepare", side_effect=AssertionError("No reprepare")),
            patch.object(ReadOnlyToolGateway, "execute", side_effect=AssertionError("No redispatch")),
            patch.object(TreeSitterSymbols, "parse", side_effect=AssertionError("No parser replay")),
        ):
            async with open_checkpoint_store(checkpoint) as saver:
                values = await self.finish(self.coordinator(saver), position)
            self.assertEqual(await self.cycle.execute_tool_once(f.identity, self.group, call), observed)
            self.assertEqual(self.gateway.result(f.identity, self.call_id), record)
        self.assertEqual(len(visits), 1)
        self.assertEqual(self.facts(), facts)
        self.assert_group_result(values, "ready")
        self.assertEqual((f.repo / "invoice.py").read_bytes(), self.source_bytes)
        status = self.index_service.status()
        self.assertFalse(status["enabled"])
        self.assertFalse(status["model_ready"])
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM tool_observations WHERE adopted=1").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM artifacts WHERE kind IN "
                "('local_index_snapshot','local_index_manifest')").fetchone()[0], 0)
            request = loads(db.execute("SELECT request FROM model_attempts").fetchone()[0])
            self.assertEqual(request["step"]["model_profile"]["adapter_version"], ADAPTER_VERSION)
            tool_request = loads(db.execute("SELECT request FROM tool_calls").fetchone()[0])
            self.assertEqual(tool_request["tool"], self.indexed.tools["parse_symbols"])
            self.assertEqual(tool_request["identity"], asdict(f.identity))
        for name in ("build_index", "semantic_search"):
            self.assertEqual(f.manager.metadata.availability(self.indexed.tools[name])["status"], "disabled")
        self.gateway.signal_stop(f.identity)
        self.assertFalse(await self.gateway.drain_run(f.identity))
        self.assertTrue(await original_gateway.drain_run(f.identity))


if __name__ == "__main__":
    unittest.main()
