"""Catalog-only upgrades retain old facts without executing prior implementations."""

from importlib.resources import files
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import ContractError, loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.runtime import native_catalog, native_patch_catalog, native_process_catalog
from devflow.runtime.health import HealthGate
from devflow.runtime.patches import PatchJournal
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.graph import GraphIdentity
from devflow.application.common.errors import StorageError
from devflow.runtime.processes import ProcessJournal
from devflow.runtime.runs import RunService
from devflow.runtime.scheduler import RunScheduler
from devflow.runtime.tools import ReadOnlyToolGateway
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import digest
from tests.adapter_contracts.execution_factories import ControlledExecutionBackend


NOW = "2026-12-06T00:00:00Z"
LATER = "2026-12-06T00:01:00Z"
_TABLES = ("tool_definitions", "tool_definition_artifacts", "tool_availability", "tool_availability_audit")
_RESOURCES = (
    "runtime/tools.py", "application/runs/limits.py", "infrastructure/sqlite/repositories/accounting.py",
    "application/tool_execution/admission.py", "infrastructure/sqlite/repositories/tools.py",
    "tools/readonly.py", "infrastructure/workspace/windows.py",
    "runtime/patches.py", "tools/patch.py", "runtime/processes.py", "tools/process.py",
    "infrastructure/execution/windows.py",
)


class NativeCatalogUpgradeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = SqliteDatabase(self.root / "business.sqlite3")
        self.db.initialize()
        (self.root / "artifacts").mkdir()
        self.store = LocalArtifactStore(self.root / "artifacts", SqliteArtifactRegistry(self.db),
            catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        self.previous_package = self.root / "previous-package-resources"
        for name in _RESOURCES:
            target = self.previous_package / name
            target.parent.mkdir(parents=True, exist_ok=True)
            # Only installation hashes these bytes. No prior code is imported or run.
            target.write_bytes(b"# Trusted prior-release resource fixture.\n" + files("devflow").joinpath(name).read_bytes())

    def state(self, *, version=None):
        with self.db.snapshot() as connection:
            where, parameters = ("", ()) if version is None else (" WHERE version=?", (version,))
            result = {table: tuple(tuple(row) for row in connection.execute(
                "SELECT rowid,* FROM " + table + where + " ORDER BY rowid", parameters)) for table in _TABLES}
            if version is None:
                result["catalog_artifacts"] = tuple(tuple(row) for row in connection.execute(
                    "SELECT rowid,* FROM catalog_artifacts ORDER BY rowid"))
            return result

    @staticmethod
    def bindings(installed):
        return installed.bindings if isinstance(installed, native_catalog.InstalledNativeCatalog) else (installed.binding,)

    def assert_old_binding_rejected(self, manager, installed, old_tools):
        health = HealthGate()
        scheduler = RunScheduler(self.db, health, DataDirectoryLease(self.root), worker_id="catalog_test")
        runs = RunService(self.db, manager.metadata, observe_root=lambda root: self.fail("No workspace access expected"))
        patch_journal = process_journal = None
        read_bindings = ()
        if isinstance(installed, native_catalog.InstalledNativeCatalog):
            read_bindings = installed.bindings
        elif isinstance(installed, native_patch_catalog.InstalledPatchCatalog):
            patch_journal = PatchJournal(scheduler, runs, manager.metadata, self.store, binding=installed.binding)
        else:
            process_journal = ProcessJournal(scheduler, runs, manager.metadata, self.store, binding=installed.binding,
                backend_factory=lambda verifier: ControlledExecutionBackend(verify_reservation=verifier))
            self.addCleanup(process_journal.close)
        gateway = ReadOnlyToolGateway(scheduler, runs, manager.metadata, self.store,
            bindings=read_bindings, patch=patch_journal, process=process_journal)
        identity = GraphIdentity("catalog_test", "catalog_thread", 1, "catalog_only", 1)
        with patch.object(runs, "configuration", side_effect=AssertionError("Old ref must fail before Run access")):
            for tool in old_tools:
                with self.subTest(old_tool=tool["tool_id"]), self.assertRaisesRegex(
                        AdmissionDenied, "EXECUTION_CAPABILITY_UNAVAILABLE"):
                    gateway.prepare(identity, "old_call", tool, {}, based_input_seq=0, context_revision=0,
                        source_ref=installed.snapshot["manifest_ref"])
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)

    def check_upgrade(self, module, catalog_type, previous_version, version):
        manager = catalog_type(self.db, self.store)
        with patch.object(module, "_VERSION", previous_version), patch.object(module, "files", return_value=self.previous_package):
            old = manager.install(created_at=NOW)
        old_tools = tuple(loads(binding.tool) for binding in self.bindings(old))
        old_definitions = {tool["tool_id"]: manager.metadata.definition(tool) for tool in old_tools}
        old_manifest = manager.metadata.read_artifact(old.snapshot["manifest_ref"], 1048576)
        with self.db.transaction() as tx:
            manager.metadata.set_availability(tx, old_tools[0], expected_revision=1, status="enabled",
                evidence_ref=old.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        previous_state = self.state(version=previous_version)
        with self.db.snapshot() as connection:
            old_artifacts = tuple(tuple(row) for row in connection.execute("SELECT * FROM catalog_artifacts ORDER BY id"))

        installed = manager.install(created_at=LATER)
        self.assertEqual(installed.snapshot["version"], version)
        self.assertEqual(self.state(version=previous_version), previous_state)
        self.assertEqual(manager.metadata.read_artifact(old.snapshot["manifest_ref"], 1048576), old_manifest)
        with self.db.snapshot() as connection:
            for row in old_artifacts:
                self.assertEqual(tuple(connection.execute("SELECT * FROM catalog_artifacts WHERE id=?", (row[0],)).fetchone()), row)

        registry = ToolRegistry(manager.metadata.read_artifact, manager.metadata.availability)
        new_tools = tuple(loads(binding.tool) for binding in self.bindings(installed))
        new_manifest = loads(manager.metadata.read_artifact(installed.snapshot["manifest_ref"], 1048576))
        self.assertEqual(new_manifest["tools"], list(new_tools))
        self.assertEqual(new_manifest["version"], version)
        self.assertEqual(installed.snapshot["catalog_digest"], digest(new_manifest))
        for binding, old_tool, tool in zip(self.bindings(installed), old_tools, new_tools, strict=True):
            with self.subTest(tool=tool["tool_id"]):
                registry.register(old_tool)
                registry.register(tool)
                old_definition = registry.resolve(old.snapshot, old_tool)
                self.assertEqual(old_definition, old_definitions[tool["tool_id"]])
                definition = registry.resolve(installed.snapshot, tool)
                self.assertEqual(tool["version"], version)
                self.assertEqual(definition["version"], version)
                self.assertEqual(binding.handler_key, f"devflow_native_{tool['tool_id'].split('.')[1]}_v{version}")
                self.assertEqual(definition["origin"]["handler_key"], binding.handler_key)
                self.assertEqual(definition["origin"]["implementation_digest"], binding.implementation_digest)
                self.assertNotEqual(old_definition["origin"]["implementation_digest"], binding.implementation_digest)
                for schema in ("input_schema", "output_schema"):
                    self.assertIn(f"/v{version}/", definition[schema]["schema_id"])
                availability = registry.availability(tool)
                self.assertEqual((availability["status"], availability["revision"]), ("disabled", 1))
                with self.assertRaisesRegex(ContractError, "absent from fixed catalog"):
                    registry.resolve(installed.snapshot, old_tool)
        self.assertEqual(registry.availability(old_tools[0])["status"], "enabled")
        for tool in old_tools[1:]:
            self.assertEqual(registry.availability(tool)["status"], "disabled")
        with self.db.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_availability_audit").fetchone()[0], len(old_tools) * 2 + 1)
        self.assert_old_binding_rejected(manager, installed, old_tools)

        state, blobs = self.state(), set((self.root / "artifacts").iterdir())
        restarted = catalog_type(SqliteDatabase(self.db.path), self.store)
        with patch.object(self.store, "publish_catalog_raw", side_effect=AssertionError("Exact reinstall must reuse bytes")):
            self.assertEqual(restarted.install(created_at=LATER), installed)
        self.assertEqual(self.state(), state)
        self.assertEqual(set((self.root / "artifacts").iterdir()), blobs)

        # Changing bytes under the prior version remains a conflict, never a repair.
        with patch.object(module, "_VERSION", previous_version):
            with self.assertRaisesRegex(StorageError, "different definition"):
                restarted.install(created_at=LATER)
        self.assertEqual(self.state(version=previous_version), previous_state)

    def test_read_catalog_v8_to_v16_retains_previous_enabled_definition(self):
        self.check_upgrade(native_catalog, native_catalog.NativeReadCatalog, 8, 16)

    def test_read_catalog_v5_to_v16_retains_main_version(self):
        self.check_upgrade(native_catalog, native_catalog.NativeReadCatalog, 5, 16)

    def test_patch_catalog_v6_to_v14_retains_previous_enabled_definition(self):
        self.check_upgrade(native_patch_catalog, native_patch_catalog.NativePatchCatalog, 6, 14)

    def test_patch_catalog_v3_to_v14_retains_main_version(self):
        self.check_upgrade(native_patch_catalog, native_patch_catalog.NativePatchCatalog, 3, 14)

    def test_process_catalog_v5_to_v13_retains_previous_enabled_definition(self):
        self.check_upgrade(native_process_catalog, native_process_catalog.NativeProcessCatalog, 5, 13)

    def test_process_catalog_v2_to_v13_retains_main_version(self):
        self.check_upgrade(native_process_catalog, native_process_catalog.NativeProcessCatalog, 2, 13)

    def test_read_catalog_v10_to_v16_retains_named_tool_candidate(self):
        self.check_upgrade(native_catalog, native_catalog.NativeReadCatalog, 10, 16)

    def test_patch_catalog_v8_to_v14_retains_named_tool_candidate(self):
        self.check_upgrade(native_patch_catalog, native_patch_catalog.NativePatchCatalog, 8, 14)

    def test_process_catalog_v7_to_v13_retains_named_tool_candidate(self):
        self.check_upgrade(native_process_catalog, native_process_catalog.NativeProcessCatalog, 7, 13)

    def test_read_catalog_v12_to_v16_retains_published_desktop_definition(self):
        self.check_upgrade(native_catalog, native_catalog.NativeReadCatalog, 12, 16)

    def test_patch_catalog_v10_to_v14_retains_published_desktop_definition(self):
        self.check_upgrade(native_patch_catalog, native_patch_catalog.NativePatchCatalog, 10, 14)

    def test_process_catalog_v9_to_v13_retains_published_desktop_definition(self):
        self.check_upgrade(native_process_catalog, native_process_catalog.NativeProcessCatalog, 9, 13)


if __name__ == "__main__":
    unittest.main()
