"""Opt-in real local index through one mapped, persisted model tool group.

The actor/source setup and small ToolCycle root are explicit fixtures. The
original Gateway owns reservation, build publication, query and retirement.
"""

from dataclasses import asdict, replace
from hashlib import sha256
import os
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from contracts.validation import loads
from devflow.agent.graph_adapter import DurableGraphAdapter
from devflow.agent.tool_cycle import compile_tool_cycle_graph
from devflow.context.builder_v2 import GenericContextBuilder
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION, LangChainTransport
from devflow.infrastructure.models.runtime_bindings import BoundModelCredentials
from devflow.runtime import model_dispatch
from devflow.runtime.dispatch import GraphCoordinator
from devflow.runtime.local_index_bindings import LocalIndexBuildJob
from devflow.runtime.local_index_catalog import LocalIndexCatalog
from devflow.runtime.local_index_runtime import LocalIndexRuntime
from devflow.runtime.local_index_service import LocalIndexService
from devflow.runtime.observation_gateway import ObservationGateway
from devflow.application.common.artifacts import ArtifactRef
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.local_embeddings import SemanticSearchSettings
from devflow.tools.validation import canonical_bytes, digest
from tests.agent.test_workflows import compile_workflow_root
from tests.integration.test_langchain_dispatch import _DispatchMeter
from tests.models.generic_fixtures import tool_response
from tests.runtime.test_tool_cycle import ToolCycleFixture


class SemanticRecoveryFixture(ToolCycleFixture):
    def setUp(self):
        def manager(database, store):
            catalog = LocalIndexCatalog(database, store)
            self.index_service = LocalIndexService(database, store)
            self.index_runtime = LocalIndexRuntime(self.index_service)
            self.indexed = catalog.install(self.index_runtime.context, created_at="2026-12-09T00:00:00Z")
            self.index_runtime.select_build_tool(self.indexed.tools["build_index"])
            manifest = {"catalog_id": "b-semantic-consumer", "version": 1,
                "tools": [self.indexed.tools[name] for name in ("build_index", "semantic_search")]}
            snapshot = {"catalog_id": manifest["catalog_id"], "version": 1,
                "catalog_digest": digest(manifest),
                "manifest_ref": catalog._publish(manifest, "2026-12-09T00:00:00Z")}
            catalog.install = lambda **kwargs: SimpleNamespace(snapshot=snapshot, bindings=(),
                tools={"read_file": self.indexed.tools["build_index"], "semantic_search": self.indexed.tools["semantic_search"]})
            return catalog

        with patch("tests.integration.test_readonly_gateway.NativeReadCatalog", manager):
            super().setUp()
        f = self.fixture
        self.original = b"def invoice_total(invoice):\n    return sum(invoice)\n"
        (f.repo / "invoice.py").write_bytes(self.original)
        self.assertTrue(self.index_service.configure(SemanticSearchSettings(
            True, os.environ["DEVFLOW_TEST_MODEL_PATH"]))["model_ready"])
        f.profile = {**f.profile, "adapter_version": ADAPTER_VERSION}
        f.model = replace(f.model, profile=f.profile)
        f.credentials = BoundModelCredentials(f.binding, f.model, f.resolver)
        f.estimate_policy = replace(f.estimate_policy, profile_sha256=sha256(canonical_bytes(f.profile)).hexdigest())
        self.calls = (
            ("build_index", "build_original", {"paths": ["invoice.py"], "scope": ".", "max_files": 1}),
            ("semantic_search", "search_original", {"query": "compute invoice total", "scope": ".", "top_k": 1}),
            ("semantic_search", "search_changed", {"query": "compute invoice total", "scope": ".", "top_k": 1}),
        )

        async def response(request):
            f.http_calls.append(request)
            self.assertEqual((request.method, request.url.host, request.url.path),
                ("POST", "example.invalid", "/v1/responses"))
            value = tool_response("openai")
            value["output"] = [tool_response("openai", name=name, call_id=call_id, arguments=args)["output"][0]
                for name, call_id, args in self.calls]
            return httpx.Response(200, json=value)

        async def context(fixture):
            publication = f.sources.prepare_exposure(f.run["id"], model_profile=f.profile, role="actor",
                tools=tuple((name, self.indexed.tools[name]) for name in ("build_index", "semantic_search")))
            with f.db.transaction() as tx:
                exposure = f.sources.register_exposure(tx, f.identity, publication, server_now=f.now)
                trigger_id = tx.execute("SELECT trigger_message_id FROM run_inputs WHERE run_id=?",
                    (f.run["id"],)).fetchone()[0]
                tx.commit()
            material = f.sources.load_tool_material(f.run["id"], exposure.reference)
            spec = f.dispatch_spec(exposure)
            provider = model_dispatch._provider(spec, material, artifacts=f.artifacts, credentials=f.credentials)
            self.addAsyncCleanup(provider.aclose)
            self.assertIs(type(provider._transport), LangChainTransport)
            trigger = f.sources.acquire(f.run["id"], trigger_id, kind="trigger", server_now=f.now)
            unit = f.sources.prepare_unit(trigger, unit_id="trigger", ordinal=0, mandatory=True, server_now=f.now)
            prepared = GenericContextBuilder(_DispatchMeter(spec, provider, material),
                tool_exposure_ref=asdict(exposure.reference)).build(assembly_id="semantic-group",
                    context=f.context, model_profile=f.profile, role="actor", units=(unit,),
                    sources=(trigger.source,), exposure=exposure.snapshot, capacity=f.capacity, server_now=f.now)
            return provider, prepared, exposure, material

        f.http_handler, f.build_context = response, MethodType(context, f)
        self.sequence = 0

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

    def coordinator(self, saver):
        def factory(identity):
            graph = compile_workflow_root(saver, compile_tool_cycle_graph(self.cycle, max_calls=3),
                ("identity", "group_ref"), ("tool_cycle_result", "group_evidence_ref"))
            self.driver = DurableGraphAdapter(graph, saver, identity)
            return self.driver
        return GraphCoordinator(self.fixture.scheduler, factory, human=self.human)

    def segment(self):
        self.sequence += 1
        return f"semantic_group_{self.sequence}"

    async def at_call(self, coordinator, position, call_id):
        for _ in range(20):
            snapshot = await self.driver.graph.aget_state(self.driver.config, subgraphs=True)
            if (position.tasks and position.tasks[-1].node == "execute_one_tool"
                    and snapshot.tasks[0].state.values["call_state"]["call_id"] == call_id):
                return position
            self.assertFalse(position.waits)
            position = await coordinator.advance(position, self.segment())
        self.fail("Original group did not reach the requested call")

    def data(self, call_id):
        f = self.fixture
        result = self.gateway.result(f.identity, call_id)
        self.assertEqual((result.status, result.adopted), ("succeeded", True), result)
        content = loads(f.store.read_internal(ArtifactRef(**result.result["data_ref"]), run_id=f.run["id"]))
        self.assertIsNone(content["error_code"])
        return content["data"]

    async def exercise(self):
        await self.setup_cycle()
        f = self.fixture
        self.assertEqual(len(self.group.call_ids), 3)
        build, search, stale = self.group.call_ids
        checkpoint = f.root / "semantic_recovery.sqlite3"
        async with open_checkpoint_store(checkpoint) as saver:
            coordinator = self.coordinator(saver)
            position = await coordinator.start(f.identity, self.segment(), {"identity": asdict(f.identity),
                "group_ref": self.group.group_ref, "input_cursor": {"applied_input_seq": 0, "context_revision": 0}})
            position = await self.at_call(coordinator, position, search)
            build_data = self.data(build)
            with patch.object(self.index_service, "prepare_build", side_effect=AssertionError("Query must not build")):
                position = await self.at_call(coordinator, position, stale)
            found = self.data(search)
            self.assertEqual([item["path"] for item in found["matches"]], ["invoice.py"])
            self.assertEqual(found["matches"][0]["sha256"], sha256(self.original).hexdigest())
            self.assertIn("invoice_total", found["matches"][0]["text"])
            self.assertEqual(found["coverage"]["stale_hits"], 0)
            self.assertFalse(found["coverage"]["complete"])
            self.assertEqual(found["index_revision"], build_data["index"]["revision"])
            self.assertTrue((await self.driver.stop_and_drain(timeout=5)).writers_stopped)

        changed = b"def unrelated():\n    return 'source changed after indexing'\n"
        (f.repo / "invoice.py").write_bytes(changed)
        # Keep the actual Gateway owner; only the stopped graph is reconstructed.
        with patch.object(self.index_service, "prepare_build", side_effect=AssertionError("No stale-query rebuild")):
            async with open_checkpoint_store(checkpoint) as saver:
                coordinator = self.coordinator(saver)
                for _ in range(12):
                    if position.kind == "completion_candidate":
                        break
                    position = await coordinator.advance(position, self.segment())
                self.assertEqual(position.kind, "completion_candidate")
                values = (await self.driver.graph.aget_state(self.driver.config)).values
                self.assertEqual(values["tool_cycle_result"], "ready")
        rejected = self.data(stale)
        self.assertEqual(rejected["matches"], [])
        self.assertEqual(rejected["coverage"]["stale_hits"], 1)
        self.assertEqual(rejected["index_revision"], found["index_revision"])
        self.assertEqual((f.repo / "invoice.py").read_bytes(), changed)
        replay = f.sources.replay.acquire(f.identity, f.prepared_step.model_step_id, server_now=f.now)
        messages = loads(replay.messages)
        self.assertEqual(len(messages), 4)
        self.assertEqual([item["message"]["tool_call_id"] for item in messages[1:]], [item[1] for item in self.calls])
        self.assertEqual(loads(messages[-1]["message"]["content"])["facts"]["data"]["data"], rejected)
        with f.db.snapshot() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM tool_calls WHERE status='succeeded' AND adopted=1").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT count(*) FROM tool_group_results").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM artifacts WHERE kind IN "
                "('local_index_snapshot','local_index_manifest')").fetchone()[0], 2)
        self.assertEqual(len(f.http_calls), 1)
        self.gateway.signal_stop(f.identity)
        self.assertTrue(await self.gateway.drain_run(f.identity))


def actual_suite():
    class ActualSemanticRecoveryTests(SemanticRecoveryFixture, unittest.IsolatedAsyncioTestCase):
        async def test_mapped_build_query_and_reopened_stale_query(self):
            await self.exercise()

    return unittest.TestSuite([ActualSemanticRecoveryTests("test_mapped_build_query_and_reopened_stale_query")])
