"""Index binding policy, exact disabled publication and original-UoW settlement."""

from dataclasses import asdict, replace
import os
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from contracts.validation import ContractError, loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.workspace.windows import WindowsWorkspace
from devflow.runtime.local_index_bindings import (
    LocalIndexBuildJob, LocalIndexBuildObservation, LocalIndexContext, LocalIndexObservation,
)
from devflow.runtime.local_index_catalog import LocalIndexCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.artifacts import ArtifactAccessDenied
from devflow.tools.executor import ExecutionControl
from devflow.tools.index_queries import IndexWorkspace
from devflow.tools.local_embeddings import SemanticSearchSettings
from devflow.tools.native_types import NativeObservation
from devflow.tools.readonly import ReadOnlyLimits
from devflow.tools.registry import ToolRegistry
from tests.runtime import test_local_index_service as fixtures


NOW = fixtures.NOW


class LocalIndexBindingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        original = fixtures.LocalIndexServiceTests("test_default_disabled_never_touches_model_or_sources")
        original.addCleanup = self.addCleanup
        original.setUp()
        self.original = original
        self.db, self.store, self.service = original.db, original.store, original.service
        self.identity, self.index_workspace = original.identity, original.index_workspace
        self.workspace = SimpleNamespace(root_identity=self.index_workspace.root_identity)
        self.guard = lambda path, operation: True
        self.control = original.control
        self.limits = ReadOnlyLimits(max_total_read_bytes=32 * 1024 * 1024, max_result_bytes=12000)
        self.checked = []
        self.context = LocalIndexContext(self.identity, self.index_workspace, self.service,
            authorize=lambda: self.checked.append("authority"))

    def observer(self, operation="parse_symbols", context=None):
        def provider(identity):
            self.assertEqual(identity, self.identity)
            return self.context if context is None else context
        return LocalIndexObservation(operation, provider, identity=self.identity)

    async def observe(self, observer, arguments=None):
        return await observer.observe_async(self.workspace, arguments or {},
            access_guard=self.guard, control=self.control, limits=self.limits)

    async def test_symbol_binding_forwards_original_facts_limits_and_guard_without_semantic_model(self):
        result = NativeObservation({"symbols": []}, {"original": True}, False)
        query = SimpleNamespace(get_symbols=AsyncMock(return_value=result))
        with patch.object(self.service, "query_tools", return_value=query) as create:
            self.assertIs(await self.observe(self.observer(), {"path": "one.py"}), result)
        arguments = create.call_args
        self.assertEqual(arguments.args, (self.identity.run_id, self.workspace, self.index_workspace))
        self.assertIs(arguments.kwargs["access_guard"], self.guard)
        self.assertIs(arguments.kwargs["control"], self.control)
        self.assertEqual(arguments.kwargs["max_total_read_bytes"], 32 * 1024 * 1024)
        self.assertEqual(arguments.kwargs["max_result_bytes"], 12000)
        self.assertEqual((arguments.kwargs["record"], arguments.kwargs["symbols"]), (None, True))
        query.get_symbols.assert_awaited_once_with({"path": "one.py"}, self.control)
        self.assertEqual(self.checked, ["authority", "authority"])
        self.assertFalse(self.service.status()["enabled"])

    async def test_semantic_without_original_committed_record_refuses_before_query(self):
        with patch.object(self.service, "query_tools", side_effect=AssertionError("No implicit build/query")):
            with self.assertRaises(ContractError) as error:
                await self.observe(self.observer("semantic_search"))
        self.assertEqual(error.exception.code, "INDEX_NOT_READY")

    async def test_semantic_uses_exact_original_record_only(self):
        self.original.configure()
        prepared = await self.original.prepare()
        context = replace(self.context, record=prepared.record)
        result = NativeObservation({"matches": []}, {}, True)
        query = SimpleNamespace(semantic_search=AsyncMock(return_value=result))
        with patch.object(self.service, "query_tools", return_value=query) as create:
            self.assertIs(await self.observe(self.observer("semantic_search", context), {"scope": "."}), result)
        self.assertIs(create.call_args.kwargs["record"], prepared.record)
        self.assertFalse(create.call_args.kwargs["symbols"])

    async def test_wrong_identity_or_root_refuses_before_engine(self):
        for context in (replace(self.context, identity=replace(self.identity, execution_epoch=2)),
                replace(self.context, workspace=replace(self.index_workspace,
                    root_identity=replace(self.index_workspace.root_identity, file_id=99)))):
            with self.subTest(epoch=context.identity.execution_epoch, root=context.workspace.root_identity.file_id):
                with patch.object(self.service, "query_tools", side_effect=AssertionError("No query")):
                    with self.assertRaises(ContractError) as error:
                        await self.observe(self.observer(context=context))
                self.assertEqual(error.exception.code, "INDEX_CONTEXT_MISMATCH")

    async def test_original_revocation_after_query_is_a_known_failed_observation(self):
        result = NativeObservation({"symbols": []}, {}, False)
        count = 0

        def authorize():
            nonlocal count
            count += 1
            if count > 1:
                raise AdmissionDenied("POLICY_CHANGED")

        context = replace(self.context, authorize=authorize)
        query = SimpleNamespace(get_symbols=AsyncMock(return_value=result))
        with patch.object(self.service, "query_tools", return_value=query):
            with self.assertRaises(ContractError) as error:
                await self.observe(self.observer(context=context))
        self.assertEqual(error.exception.code, "POLICY_CHANGED")

    async def test_stop_before_query_does_not_resolve_context_or_start_worker(self):
        observer = LocalIndexObservation("parse_symbols", lambda identity: (_ for _ in ()).throw(
            AssertionError("No context read")), identity=self.identity)
        self.control = ExecutionControl(monotonic() + 30, lambda: True)
        with self.assertRaises(ContractError) as error:
            await self.observe(observer)
        self.assertEqual(error.exception.code, "TOOL_CANCELLED")

    def test_synchronous_or_unbound_dispatch_cannot_create_an_event_loop(self):
        with patch("asyncio.run", side_effect=AssertionError("No private loop")):
            with self.assertRaises(AdmissionDenied) as error:
                self.observer().observe(self.workspace, {}, access_guard=self.guard,
                    control=self.control, limits=self.limits)
        self.assertEqual(error.exception.code, "ASYNC_OBSERVATION_REQUIRED")

    async def test_build_job_uses_original_authority_and_settles_with_original_receipt_uow(self):
        self.original.configure()
        workspace = self.original.workspace
        workspace.root_identity = self.index_workspace.root_identity
        job = LocalIndexBuildJob(lambda identity: self.context)
        authorized = []
        with patch("devflow.runtime.local_index_service.LocalSemanticIndex.build",
                AsyncMock(return_value=self.original.index)):
            prepared = await job.prepare(self.identity, "original-build-call", workspace,
                paths=("one.py",), scope=".", access_guard=self.guard, control=self.control,
                authorize=lambda: authorized.append("original-claim"))
        self.assertGreaterEqual(len(authorized), 3)
        result = job.result(prepared)
        self.assertEqual(result.data["index"], asdict(prepared.record))
        with self.db.transaction() as tx:
            job.settle_in(tx, prepared, identity=self.identity, call_id="original-build-call",
                recheck=lambda current: None, created_at=NOW)
        with self.assertRaises(ArtifactAccessDenied):
            self.store.read_internal(prepared.record.snapshot_ref, run_id=self.identity.run_id)
        with self.db.transaction() as tx:
            tx.execute("CREATE TABLE original_receipt_fixture (call_id TEXT PRIMARY KEY, result TEXT NOT NULL)")
            record = job.settle_in(tx, prepared, identity=self.identity, call_id="original-build-call",
                recheck=lambda current: None, created_at=NOW)
            tx.execute("INSERT INTO original_receipt_fixture VALUES (?,?)", (record.call_id, "original-result"))
            tx.commit()
        self.assertEqual(self.store.read_internal(record.snapshot_ref, run_id=self.identity.run_id), b"trusted-test-index")
        with self.assertRaises(AdmissionDenied):
            with self.db.transaction() as tx:
                job.settle_in(tx, prepared, identity=self.identity, call_id="foreign-call",
                    recheck=lambda current: None, created_at=NOW)


class LocalIndexCatalogTests(unittest.TestCase):
    def setUp(self):
        original = fixtures.LocalIndexServiceTests("test_default_disabled_never_touches_model_or_sources")
        original.addCleanup = self.addCleanup
        original.setUp()
        self.original = original
        root = original.root / "catalog-index-artifacts"
        root.mkdir()
        self.store = LocalArtifactStore(root, SqliteArtifactRegistry(original.db),
            catalog_registry=SqliteCatalogArtifactRegistry(original.db))
        self.manager = LocalIndexCatalog(original.db, self.store)
        self.context = LocalIndexContext(original.identity, original.index_workspace,
            original.service, authorize=lambda: None)

    def test_install_exact_disabled_idempotent_without_model_engine_or_runtime_work(self):
        with patch("devflow.tools.symbol_index.TreeSitterSymbols.__init__", side_effect=AssertionError("No parser")), \
                patch("devflow.tools.local_embeddings.SemanticSearchSettings.create_embeddings", side_effect=AssertionError("No model")):
            installed = self.manager.install(lambda identity: self.context, created_at=NOW)
        self.assertEqual(set(installed.tools), {"parse_symbols", "build_index", "semantic_search"})
        self.assertEqual((installed.snapshot["catalog_id"], installed.snapshot["version"]), ("devflow_local_index", 7))
        registry = ToolRegistry(self.manager.metadata.read_artifact, self.manager.metadata.availability)
        for binding in installed.bindings:
            registry.register(binding.reference())
            self.assertEqual(registry.resolve(installed.snapshot, binding.reference()), binding.document())
            self.assertEqual(registry.availability(binding.reference())["status"], "disabled")
            self.assertTrue(binding.async_dispatch)
            self.assertIsNone(binding.argument_cursor)
            self.assertIsNone(binding.result_cursor)
            self.assertIsNotNone(binding.factory_for)
            handler = binding.factory_for(self.original.identity)
            if binding.reference()["tool_id"] == "native.build_index":
                self.assertIsInstance(handler, LocalIndexBuildObservation)
            else:
                self.assertEqual(handler._identity, self.original.identity)
        with self.original.db.snapshot() as reader:
            before = tuple(reader.iterdump())
        with patch.object(self.store, "publish_catalog_raw", side_effect=AssertionError("No republication")):
            self.assertEqual(self.manager.install(lambda identity: self.context, created_at=NOW), installed)
        with self.original.db.snapshot() as reader:
            self.assertEqual(tuple(reader.iterdump()), before)
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)

    def test_published_input_has_exact_engine_arguments_and_wrapped_output_rejects_extras(self):
        installed = self.manager.install(lambda identity: self.context, created_at=NOW)
        registry = ToolRegistry(self.manager.metadata.read_artifact, self.manager.metadata.availability)
        for binding in installed.bindings:
            definition = binding.document()
            registry.schemas.validate(definition["output_schema"], {"data": None, "error_code": "TOOL_CANCELLED"}, 262144)
            with self.assertRaises(ContractError):
                registry.schemas.validate(definition["output_schema"], {"data": {}, "error_code": None}, 262144)
            data = loads(self.manager.metadata.read_artifact(definition["input_schema"]["document_ref"], 1048576))
            self.assertFalse(data["additionalProperties"])
            self.assertEqual(set(binding.integer_fields), {binding.item_limit_field})


def actual_suite():
    """Only the narrow new async adapter, with actual T engines and model."""
    class ActualLocalIndexBindingTests(LocalIndexBindingTests):
        async def test_actual_parser_and_semantic_original_context(self):
            original = self.original
            directory = original.root / "actual-binding-workspace"
            directory.mkdir()
            (directory / "one.py").write_text("def parse_invoice_total(invoice):\n    return sum(invoice)\n", encoding="utf-8")
            workspace = WindowsWorkspace(str(directory))
            self.index_workspace = IndexWorkspace("workspace", "f" * 64, workspace.root_identity)
            self.workspace = workspace
            self.service.configure(SemanticSearchSettings(True, os.environ["DEVFLOW_TEST_MODEL_PATH"]))
            self.context = replace(self.context, workspace=self.index_workspace)
            self.control = ExecutionControl(monotonic() + 90, lambda: False)
            job = LocalIndexBuildJob(lambda identity: self.context)
            prepared = await job.prepare(self.identity, "actual-build-call", workspace,
                paths=("one.py",), scope=".", access_guard=self.guard, control=self.control,
                authorize=lambda: None)
            with self.db.transaction() as tx:
                record = job.settle_in(tx, prepared, identity=self.identity, call_id="actual-build-call",
                    recheck=lambda current: None, created_at=NOW)
                tx.commit()
            self.context = replace(self.context, record=record)
            semantic = await self.observe(self.observer("semantic_search"),
                {"query": "compute invoice total", "scope": ".", "top_k": 1})
            self.assertEqual(semantic.data["matches"][0]["path"], "one.py")
            self.assertFalse(semantic.data["coverage"]["complete"])
            symbols = await self.observe(self.observer("parse_symbols"), {"path": "one.py", "language": "python",
                "symbol_kinds": ["function"], "max_symbols": 10})
            self.assertEqual(symbols.data["symbols"][0]["name"], "parse_invoice_total")
    return unittest.TestSuite([ActualLocalIndexBindingTests("test_actual_parser_and_semantic_original_context")])
