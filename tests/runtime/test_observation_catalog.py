"""Exact observation definitions are registered disabled without altering legacy catalogs."""

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.validation import ContractError, loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.runtime.observation_catalog import NativeObservationCatalog
from devflow.tools.directory_search import directory_search_schemas
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes


NOW = "2026-12-07T00:00:00Z"


class ObservationCatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.db = SqliteDatabase(self.root / "business.sqlite3")
        self.db.initialize()
        (self.root / "artifacts").mkdir()
        self.store = LocalArtifactStore(self.root / "artifacts", SqliteArtifactRegistry(self.db),
            catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        self.manager = NativeObservationCatalog(self.db, self.store)

    def test_install_is_exact_disabled_and_idempotent_and_does_not_rebind_legacy(self):
        legacy_manager = NativeReadCatalog(self.db, self.store)
        legacy = legacy_manager.install(created_at=NOW)
        before = {name: legacy_manager.metadata.definition(tool) for name, tool in legacy.tools.items()}
        installed = self.manager.install(created_at=NOW)
        self.assertEqual(set(installed.tools), {"native.list_directory"})
        binding = installed.bindings[0]
        registry = ToolRegistry(self.manager.metadata.read_artifact, self.manager.metadata.availability)
        registry.register(binding.reference())
        self.assertEqual(registry.resolve(installed.snapshot, binding.reference()), binding.document())
        self.assertEqual(registry.availability(binding.reference())["status"], "disabled")
        self.assertEqual({name: legacy_manager.metadata.definition(tool) for name, tool in legacy.tools.items()}, before)
        with self.db.snapshot() as reader:
            state = tuple(reader.iterdump())
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_calls").fetchone()[0], 0)
        with patch.object(self.store, "publish_catalog_raw", side_effect=AssertionError("No new publication")):
            self.assertEqual(self.manager.install(created_at=NOW), installed)
        with self.db.snapshot() as reader:
            self.assertEqual(tuple(reader.iterdump()), state)

    def test_proposal_input_and_full_profile_are_pinned_and_output_is_wrapped(self):
        installed = self.manager.install(created_at=NOW)
        binding = installed.bindings[0]
        definition = binding.document()
        inputs, data = directory_search_schemas("list_directory")
        registry = ToolRegistry(self.manager.metadata.read_artifact, self.manager.metadata.availability)
        actual = loads(self.manager.metadata.read_artifact(definition["input_schema"]["document_ref"], 1048576))
        self.assertEqual(actual, inputs)
        description = loads(self.manager.metadata.read_artifact(definition["description_ref"], 1048576))
        self.assertEqual(description["policy"]["profile"], "directory-depth-v1")
        self.assertEqual(description["policy"]["max_scan_entries"], 10000)
        self.assertEqual(len(description["proposal_sha256"]), 64)
        registry.schemas.validate(definition["output_schema"], {"data": None, "error_code": "TOOL_CANCELLED"}, 262144)
        with self.assertRaises(ContractError):
            registry.schemas.validate(definition["output_schema"], {"data": {"entries": []}, "error_code": None}, 262144)

    def test_binding_rejects_replaced_definition_and_returned_documents_are_detached(self):
        binding = self.manager.install(created_at=NOW).bindings[0]
        candidate = binding.document()
        candidate["limits"]["max_items"] += 1
        with self.assertRaises(ValueError):
            replace(binding, definition=canonical_bytes(candidate))
        candidate["required_capabilities"] = ["workspace_write"]
        with self.assertRaises(ValueError):
            replace(binding, definition=canonical_bytes(candidate))
        reference = binding.reference()
        reference["tool_id"] = "substituted"
        self.assertEqual(binding.reference()["tool_id"], "native.list_directory")
        with self.assertRaises(ValueError):
            replace(binding, integer_fields=())


if __name__ == "__main__":
    unittest.main()
