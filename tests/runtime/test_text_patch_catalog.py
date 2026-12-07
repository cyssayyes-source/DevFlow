"""Named text catalogs retain exact disabled references and bounded profiles."""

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
from devflow.runtime.text_patch_catalog import NativeTextPatchCatalog
from devflow.tools.registry import ToolRegistry
from devflow.tools.text_write import text_write_schema
from devflow.tools.validation import canonical_bytes


class TextPatchCatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.db = SqliteDatabase(root / "business.sqlite3")
        self.db.initialize()
        (root / "artifacts").mkdir()
        self.store = LocalArtifactStore(root / "artifacts", SqliteArtifactRegistry(self.db),
            catalog_registry=SqliteCatalogArtifactRegistry(self.db))
        self.manager = NativeTextPatchCatalog(self.db, self.store)
        self.installed = self.manager.install(created_at="2026-12-07T00:00:00Z")

    def test_exact_disabled_install_reuses_both_definitions_and_no_business_rows(self):
        self.assertEqual(set(self.installed.tools), {"write_file", "edit_file"})
        for operation, tool in self.installed.tools.items():
            self.assertEqual(tool["tool_id"], "native." + operation)
            self.assertEqual(self.manager.metadata.availability(tool)["status"], "disabled")
        with self.db.snapshot() as connection:
            before = tuple(connection.iterdump())
            for table in ("tool_calls", "change_sets", "file_changes", "approvals"):
                self.assertEqual(connection.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)
        with patch.object(self.store, "publish_catalog_raw", side_effect=AssertionError("No reinstall publication")):
            self.assertEqual(self.manager.install(created_at="2026-12-07T01:00:00Z"), self.installed)
        with self.db.snapshot() as connection:
            self.assertEqual(tuple(connection.iterdump()), before)

    def test_exact_proposal_schemas_image_policy_and_binding_names_are_fixed(self):
        for binding in self.installed.bindings:
            tool = self.installed.tools[binding.operation]
            registry = ToolRegistry(self.manager.metadata.read_artifact, self.manager.metadata.availability)
            registry.register(tool)
            definition = registry.resolve(self.installed.snapshot, tool)
            self.assertEqual(loads(self.manager.metadata.read_artifact(definition["input_schema"]["document_ref"], 1048576)),
                text_write_schema(binding.operation))
            policy = loads(self.manager.metadata.read_artifact(definition["description_ref"], 1048576))["policy"]
            self.assertEqual((policy["operation"], policy["max_files"], policy["default_expected_matches"]), (binding.operation, 1, 1))
            self.assertEqual(definition["recovery_class"], "verifiable_write")
            self.assertEqual(definition["required_capabilities"], ["workspace_read", "workspace_write"])
            self.assertEqual(definition["limits"]["max_items"], 1)
            with self.assertRaises(ValueError):
                replace(binding, operation="edit_file" if binding.operation == "write_file" else "write_file")
            with self.assertRaises(TypeError):
                replace(binding, tool=bytearray(binding.tool))
            reference = self.installed.tools[binding.operation]
            reference["tool_id"] = "changed"
            self.assertEqual(loads(binding.tool), tool)

    def test_schema_refuses_unbounded_extra_or_cross_tool_arguments(self):
        registry = ToolRegistry(self.manager.metadata.read_artifact, self.manager.metadata.availability)
        write = {"path": "new.txt", "mode": "create", "content": "value", "before": {"exists": False, "sha256": None},
            "encoding": "utf-8", "newline": "lf"}
        for operation, valid in (("write_file", write), ("edit_file", {"path": "file.txt", "old_text": "a", "new_text": "b",
                "expected_sha256": "a" * 64, "expected_matches": 1})):
            tool = self.installed.tools[operation]
            registry.register(tool)
            definition = registry.resolve(self.installed.snapshot, tool)
            registry.schemas.validate(definition["input_schema"], valid, 1048576)
            invalid = ({**valid, "approved": True}, {**valid, "path": "x" * 1025},
                {**valid, "content": "a" * 262145} if operation == "write_file" else {**valid, "expected_matches": 1001})
            for candidate in invalid:
                with self.subTest(operation=operation), self.assertRaises(ContractError):
                    registry.schemas.validate(definition["input_schema"], candidate, 1048576)


if __name__ == "__main__":
    unittest.main()
