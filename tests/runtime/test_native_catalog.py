"""Immutable native catalog publication through real SQLite and the blob store."""

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from contracts.tools import validate_tool_arguments
from contracts.validation import ContractError, loads
from devflow.infrastructure.artifacts import LocalArtifactStore
from devflow.infrastructure.artifacts.catalog import SqliteCatalogArtifactRegistry
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.artifacts import SqliteArtifactRegistry
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.artifacts import ArtifactIntegrityError
from devflow.application.common.errors import StorageError
from devflow.tools.registry import ToolRegistry
from devflow.tools.validation import canonical_bytes, digest


NOW = "2026-12-06T00:00:00Z"


class NativeCatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = SqliteDatabase(self.root / "business.sqlite3")
        self.database.initialize()
        (self.root / "artifacts").mkdir()
        self.store = LocalArtifactStore(self.root / "artifacts", SqliteArtifactRegistry(self.database),
                                        catalog_registry=SqliteCatalogArtifactRegistry(self.database))
        self.catalog = NativeReadCatalog(self.database, self.store)
        self.installed = self.catalog.install(created_at=NOW)
        self.registry = ToolRegistry(self.catalog.metadata.read_artifact, self.catalog.metadata.availability)
        for tool in self.installed.tools.values():
            self.registry.register(tool)

    def test_install_is_disabled_and_exact_refs_resolve(self):
        snapshot = self.installed.snapshot
        manifest = loads(self.catalog.metadata.read_artifact(snapshot["manifest_ref"], 1048576))
        self.assertEqual(snapshot["catalog_digest"], digest(manifest))
        self.assertEqual(manifest["tools"], list(self.installed.tools.values()))
        for binding in self.installed.bindings:
            tool = loads(binding.tool)
            definition = self.registry.resolve(snapshot, tool)
            self.assertEqual(definition["origin"], {"kind": "native", "handler_key": binding.handler_key,
                                                  "implementation_digest": binding.implementation_digest})
            availability = self.registry.availability(tool)
            self.assertEqual((availability["status"], availability["revision"]), ("disabled", 1))
            self.assertEqual(definition["recovery_class"], "read_only")
            self.assertEqual(definition["required_capabilities"], ["workspace_read"])
        with self.database.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM artifacts").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_availability_audit").fetchone()[0], 3)

    def test_restart_reuses_every_reference_and_preserves_availability(self):
        tools = self.installed.tools
        with self.database.transaction() as transaction:
            for operation, status in (("read_file", "enabled"), ("search_text", "revoked")):
                self.catalog.metadata.set_availability(transaction, tools[operation], expected_revision=1,
                    status=status, evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=NOW)
            transaction.commit()
        before_files = set((self.root / "artifacts").iterdir())
        restarted = NativeReadCatalog(SqliteDatabase(self.database.path), self.store)
        with patch.object(self.store, "publish_catalog_raw", side_effect=AssertionError("must reuse")):
            recovered = restarted.install(created_at=NOW)
        self.assertEqual(recovered, self.installed)
        self.assertEqual(set((self.root / "artifacts").iterdir()), before_files)
        self.assertEqual(restarted.metadata.availability(tools["read_file"])["status"], "enabled")
        self.assertEqual(restarted.metadata.availability(tools["search_text"])["status"], "revoked")
        with self.database.snapshot() as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_definitions").fetchone()[0], 3)
            self.assertEqual(connection.execute("SELECT count(*) FROM tool_availability_audit").fetchone()[0], 5)

    def test_returned_mutable_references_cannot_change_installation(self):
        snapshot, tools = self.installed.snapshot, self.installed.tools
        snapshot["manifest_ref"]["sha256"] = "b" * 64
        tools["read_file"]["version"] = 9
        self.assertNotEqual(snapshot, self.installed.snapshot)
        self.assertEqual(self.installed.tools["read_file"]["version"], 14)

    def test_changed_implementation_cannot_replace_registered_version(self):
        original = self.installed.tools["list_files"]
        with patch("devflow.runtime.native_catalog._implementation_digest", return_value="b" * 64):
            with self.assertRaisesRegex(StorageError, "different definition"):
                self.catalog.install(created_at=NOW)
        self.assertEqual(self.catalog.metadata.definition(original), self.registry.definition(original))
        self.assertEqual(self.catalog.metadata.availability(original)["revision"], 1)

    def test_corrupt_committed_catalog_bytes_cannot_be_republished_as_valid(self):
        reference = self.installed.snapshot["manifest_ref"]
        (self.root / "artifacts" / (reference["artifact_id"] + ".blob")).write_bytes(b"corrupted")
        with self.assertRaises(ArtifactIntegrityError):
            self.catalog.install(created_at=NOW)

    def test_native_input_bounds_match_frozen_contract(self):
        inputs = {
            "list_files": {"path": ".", "recursive": True, "max_entries": 1000, "cursor": "a" * 2048},
            "read_file": {"path": "hello.txt", "start_line": 9007199254740991,
                          "max_lines": 2000, "expected_sha256": "a" * 64},
            "search_text": {"path": ".", "query": "a" * 4096, "case_sensitive": False, "max_matches": 500},
        }
        counters = {"list_files": "max_entries", "read_file": "max_lines", "search_text": "max_matches"}
        for operation, arguments in inputs.items():
            definition = self.registry.definition(self.installed.tools[operation])
            with self.subTest(operation=operation):
                validate_tool_arguments(operation, 1, arguments)
                self.registry.schemas.validate(definition["input_schema"], arguments, definition["limits"]["max_argument_bytes"])
                invalid = {**arguments, counters[operation]: arguments[counters[operation]] + 1}
                with self.assertRaises(ContractError):
                    self.registry.schemas.validate(definition["input_schema"], invalid, 16384)
                with self.assertRaises(ContractError):
                    self.registry.schemas.validate(definition["input_schema"], {**arguments, "shell": "cmd"}, 16384)

    def test_fixed_output_envelope_and_bounds(self):
        samples = {
            "list_files": {"entries": [{"path": "hello.txt", "kind": "file"}], "next_cursor": None},
            "read_file": {"path": "hello.txt", "start_line": 12345, "lines": ["a" * 65536],
                          "sha256": "a" * 64, "encoding": "utf-8"},
            "search_text": {"matches": [{"path": "hello.txt", "line": 12345, "text": "needle", "sha256": "a" * 64}]},
        }
        for operation, data in samples.items():
            definition = self.registry.definition(self.installed.tools[operation])
            schema, maximum = definition["output_schema"], definition["limits"]["max_result_bytes"]
            with self.subTest(operation=operation):
                self.registry.schemas.validate(schema, {"data": data, "error_code": None}, maximum)
                self.registry.schemas.validate(schema, {"data": None, "error_code": "FILE_NOT_FOUND"}, maximum)
                for invalid in (data, {"error_code": "FILE_NOT_FOUND"}, {"data": data, "error_code": None, "extra": True},
                                {"data": None, "error_code": "x" * 129}):
                    with self.assertRaises(ContractError):
                        self.registry.schemas.validate(schema, invalid, maximum)
        definition = self.registry.definition(self.installed.tools["list_files"])
        page = deepcopy(samples["list_files"])
        page["next_cursor"] = "a" * 2048
        self.registry.schemas.validate(definition["output_schema"], {"data": page, "error_code": None}, 262144)
        page["next_cursor"] += "a"
        with self.assertRaises(ContractError):
            self.registry.schemas.validate(definition["output_schema"], {"data": page, "error_code": None}, 262144)
        definition = self.registry.definition(self.installed.tools["read_file"])
        oversized = {"data": {**samples["read_file"], "lines": ["a" * 65536] * 5}, "error_code": None}
        self.assertGreater(len(canonical_bytes(oversized)), definition["limits"]["max_result_bytes"])
        with self.assertRaises(ContractError):
            self.registry.schemas.validate(definition["output_schema"], oversized, definition["limits"]["max_result_bytes"])


if __name__ == "__main__":
    unittest.main()
