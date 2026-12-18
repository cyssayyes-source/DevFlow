"""Portable new catalogs preserve exact metadata and prior published versions."""

from hashlib import sha256
from importlib.resources import files
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime import (
    local_index_catalog, native_catalog, native_patch_catalog, native_process_catalog,
    native_skill_catalog, observation_catalog, text_patch_catalog,
)
from devflow.runtime.native_agent_catalog import NativeAgentCatalog
from devflow.runtime.native_source_digest import SOURCE_FORMAT, source_digest
from devflow.application.common.errors import StorageError
from devflow.tools.registry import ToolRegistry


NOW = "2026-12-09T06:00:00Z"
CATALOGS = (
    (native_catalog, native_catalog.NativeReadCatalog, (14, 16), 18),
    (native_patch_catalog, native_patch_catalog.NativePatchCatalog, (12, 14), 16),
    (native_process_catalog, native_process_catalog.NativeProcessCatalog, (11, 13), 15),
    (observation_catalog, observation_catalog.NativeObservationCatalog, (5, 7), 9),
    (text_patch_catalog, text_patch_catalog.NativeTextPatchCatalog, (4, 6), 8),
    (local_index_catalog, local_index_catalog.LocalIndexCatalog, (3, 5), 7),
    (native_skill_catalog, native_skill_catalog.NativeSkillCatalog, (1, 3), 5),
)


class NativeSourceDigestTests(unittest.TestCase):
    def test_release_versions_leave_previous_combined_refs_intact(self):
        for module, _, previous_versions, current in CATALOGS:
            with self.subTest(component=module.__name__):
                self.assertEqual(module._VERSION, current)
                # Each component's previous combined ToolRef occupies the next version.
                self.assertGreater(current, max(previous_versions) + 1)

    def test_only_crlf_is_normalized_and_utf8_is_required(self):
        source = b"first\nsecond\n"
        self.assertEqual(SOURCE_FORMAT, "utf8-crlf-to-lf-v1")
        self.assertEqual(source_digest(source), sha256(source).hexdigest())
        self.assertEqual(source_digest(source.replace(b"\n", b"\r\n")), source_digest(source))
        for changed in (b"first\rsecond\n", b"first\nsecond", b"first \nsecond\n", b"\xef\xbb\xbf" + source):
            self.assertNotEqual(source_digest(changed), source_digest(source))
        with self.assertRaises(UnicodeDecodeError):
            source_digest(b"\xff")


class PortableCatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = SqliteDatabase(self.root / "business.sqlite3")
        self.db.initialize()
        self.enterContext(self.db.read_session())
        self.enterContext(self.db.write_session())
        (self.root / "artifacts").mkdir()
        self.store = LocalArtifactStore(self.root / "artifacts", SqliteArtifactRegistry(self.db),
            catalog_registry=SqliteCatalogArtifactRegistry(self.db))

    def no_context(self, identity):
        self.fail("Catalog publication must not query a Run or index")

    def install(self, manager):
        if isinstance(manager, local_index_catalog.LocalIndexCatalog):
            return manager.install(self.no_context, created_at=NOW)
        return manager.install(created_at=NOW)

    def test_combined_catalog_reopens_lf_as_crlf_without_new_artifacts_or_availability(self):
        source_root = Path(str(files("devflow")))
        original_read = Path.read_bytes
        reads = []

        def source_bytes(path, *, crlf):
            content = original_read(path)
            if path.is_relative_to(source_root) and path.suffix in (".py", ".json"):
                reads.append(path)
                content = content.replace(b"\r\n", b"\n")
                return content.replace(b"\n", b"\r\n") if crlf else content
            return content

        manager = NativeAgentCatalog(self.db, self.store)
        with patch.object(Path, "read_bytes", lambda path: source_bytes(path, crlf=False)):
            installed = manager.install(created_at=NOW, index_context=self.no_context)
        self.assertEqual(installed.snapshot["version"], 10)
        for operation in ("build_index", "parse_symbols", "semantic_search"):
            self.assertEqual(installed.tools[operation]["version"], 8)
        self.assertTrue(reads)
        reads.clear()
        with self.db.snapshot() as reader:
            before = tuple(reader.iterdump())
        with patch.object(Path, "read_bytes", lambda path: source_bytes(path, crlf=True)), \
                patch.object(self.store, "publish_catalog_raw", side_effect=AssertionError("must reuse LF publication")):
            reopened = manager.install(created_at=NOW, index_context=self.no_context)
        self.assertTrue(reads)
        self.assertEqual(reopened, installed)
        with self.db.snapshot() as reader:
            self.assertEqual(tuple(reader.iterdump()), before)

    def test_upgrade_keeps_old_byte_digests_definitions_artifacts_and_enabled_state(self):
        previous = []
        for module, factory, old_versions, new_version in CATALOGS:
            manager = factory(self.db, self.store)
            for old_version in old_versions:
                with patch.object(module, "_VERSION", old_version), \
                        patch.object(module, "source_digest", lambda content: sha256(b"prior-source\n" + content).hexdigest()):
                    old = self.install(manager)
                registry = ToolRegistry(manager.metadata.read_artifact, manager.metadata.availability)
                tools = registry.catalog_tools(old.snapshot)
                for tool in tools:
                    registry.register(tool)
                with self.db.transaction() as tx:
                    manager.metadata.set_availability(tx, tools[0], expected_revision=1, status="enabled",
                        evidence_ref=old.snapshot["manifest_ref"], occurred_at=NOW)
                    tx.commit()
                previous.append((module, manager, old, tools, tuple(registry.definition(tool) for tool in tools), new_version))
        with self.db.snapshot() as reader:
            tables = ("tool_definitions", "tool_definition_artifacts", "tool_availability",
                "tool_availability_audit", "catalog_artifacts")
            before = {table: tuple(tuple(row) for row in reader.execute("SELECT rowid,* FROM " + table)) for table in tables}

        combined = NativeAgentCatalog(self.db, self.store).install(created_at=NOW, index_context=self.no_context)
        self.assertEqual(combined.snapshot["version"], 10)
        with self.db.snapshot() as reader:
            for table, rows in before.items():
                for row in rows:
                    self.assertEqual(tuple(reader.execute("SELECT rowid,* FROM " + table + " WHERE rowid=?", (row[0],)).fetchone()), row)
        current = {}
        for module, manager, old, tools, definitions, new_version in previous:
            with self.subTest(catalog=old.snapshot["catalog_id"], version=old.snapshot["version"]):
                if module not in current:
                    current[module] = self.install(manager)
                new = current[module]
                self.assertEqual(new.snapshot["version"], new_version)
                self.assertEqual(tuple(manager.metadata.definition(tool) for tool in tools), definitions)
                self.assertEqual(manager.metadata.availability(tools[0])["status"], "enabled")
                registry = ToolRegistry(manager.metadata.read_artifact, manager.metadata.availability)
                for tool in registry.catalog_tools(new.snapshot):
                    self.assertEqual(manager.metadata.availability(tool)["status"], "disabled")
                with patch.object(module, "_VERSION", old.snapshot["version"]):
                    with self.assertRaisesRegex(StorageError, "different definition"):
                        self.install(manager)


if __name__ == "__main__":
    unittest.main()
