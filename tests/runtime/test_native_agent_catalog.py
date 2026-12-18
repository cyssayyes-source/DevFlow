"""Combined publications retain exact code and owner-bound definition resources."""

from dataclasses import replace
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.runtime.desktop_profile_preset import (
    AGENT_POLICY_ID, LOGICAL_POLICY_ID, build_desktop_agent_profile, build_desktop_read_profile,
)
from devflow.runtime.native_agent_catalog import NativeAgentCatalog
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.runtime.native_patch_catalog import NativePatchCatalog
from devflow.runtime.native_process_catalog import NativeProcessCatalog
from devflow.runtime.native_skill_catalog import NativeSkillCatalog
from devflow.runtime.observation_catalog import NativeObservationCatalog
from devflow.runtime.text_patch_catalog import NativeTextPatchCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from devflow.tools.registry import ToolRegistry
from tests.runtime.support import NOW, RuntimeFixture


class NativeAgentCatalogTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.sources = []
        for factory in (NativeReadCatalog, NativePatchCatalog, NativeProcessCatalog,
                        NativeTextPatchCatalog, NativeObservationCatalog, NativeSkillCatalog):
            manager = factory(self.db, self.store)
            installed = manager.install(created_at=NOW)
            self.sources.append((manager, installed))
        with self.db.snapshot() as reader:
            self.original = {table: tuple(tuple(row) for row in reader.execute("SELECT * FROM " + table + " ORDER BY rowid"))
                for table in ("tool_definitions", "tool_definition_artifacts", "tool_availability", "tool_availability_audit")}
        self.manager = NativeAgentCatalog(self.db, self.store)
        self.installed = self.manager.install(created_at=NOW)

    def dump(self):
        with self.db.snapshot() as reader:
            return tuple(reader.iterdump())

    def test_every_definition_reference_is_republished_and_old_facts_are_preserved(self):
        registry = ToolRegistry(self.manager.metadata.read_artifact, self.manager.metadata.availability)
        tools = registry.catalog_tools(self.installed.snapshot)
        self.assertEqual(tools, tuple(self.installed.tools.values()))
        self.assertEqual({tool["tool_id"]: tool["version"] for tool in tools}, {
            "native.list_files": 19, "native.read_file": 19, "native.search_text": 19,
            "native.apply_patch": 17, "native.execute_process": 16, "native.list_directory": 10,
            "native.write_file": 9, "native.edit_file": 9,
            "native.search_skills": 6, "native.read_skill": 6})
        originals = {}
        for source, installed in self.sources:
            source_registry = ToolRegistry(source.metadata.read_artifact, source.metadata.availability)
            for tool in source_registry.catalog_tools(installed.snapshot):
                source_registry.register(tool)
                originals[tool["tool_id"]] = (source, tool, source_registry.definition(tool))
        for tool in tools:
            registry.register(tool)
            definition = registry.resolve(self.installed.snapshot, tool)
            source, original, original_definition = originals[tool["tool_id"]]
            self.assertEqual(definition["origin"], original_definition["origin"])
            self.assertNotEqual(original, tool)
            self.assertEqual(self.manager.metadata.availability(tool)["status"], "disabled")
            for key in ("description_ref", "effect_profile_ref", "permission_profile_ref", "verifier_profile_ref"):
                if definition[key] is not None:
                    self.assertNotEqual(definition[key]["artifact_id"], original_definition[key]["artifact_id"])
                    self.assertEqual(self.manager.metadata.read_artifact(definition[key], 1048576),
                        source.metadata.read_artifact(original_definition[key], 1048576))
            for key in ("input_schema", "output_schema"):
                self.assertEqual(definition[key]["sha256"], original_definition[key]["sha256"])
                self.assertEqual(definition[key]["schema_id"], original_definition[key]["schema_id"])
            with self.assertRaises(StorageError):
                self.manager.metadata.read_artifact(original["definition_ref"], 1048576)
        with self.db.snapshot() as reader:
            for table, original in self.original.items():
                current = tuple(tuple(row) for row in reader.execute(
                    "SELECT * FROM " + table + " WHERE owner_id!='devflow_native_agent' ORDER BY rowid"))
                self.assertEqual(current, original, table)
            self.assertEqual(reader.execute("SELECT count(*) FROM tool_definition_artifacts d "
                "JOIN catalog_artifacts a ON a.id=d.artifact_id WHERE d.owner_id!=a.owner_id").fetchone()[0], 0)

    def test_reopen_preserves_explicit_disabled_and_revoked_availability_without_publication(self):
        with self.db.transaction() as tx:
            for name, tool in self.installed.tools.items():
                self.manager.metadata.set_availability(tx, tool, expected_revision=1,
                    status="revoked" if name == "execute_process" else "enabled",
                    evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=NOW)
            self.manager.metadata.set_availability(tx, self.installed.tools["read_file"], expected_revision=2,
                status="disabled", evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        before = self.dump()
        with patch.object(self.store, "publish_catalog_raw", side_effect=AssertionError("must reuse original bytes")):
            reopened = NativeAgentCatalog(self.db, self.store).install(created_at=NOW)
        self.assertEqual(reopened, self.installed)
        self.assertEqual(self.dump(), before)
        copied = reopened.snapshot
        copied["version"] = 99
        reopened.tools["apply_patch"]["version"] = 99
        self.assertEqual(self.installed.snapshot["version"], 9)
        self.assertEqual(self.installed.tools["apply_patch"]["version"], 17)

    def test_changed_component_implementation_cannot_replace_combined_definition(self):
        with self.db.snapshot() as reader:
            original = tuple(tuple(row) for row in reader.execute("SELECT * FROM tool_definitions ORDER BY rowid"))
        with patch("devflow.runtime.native_patch_catalog._implementation_digest", return_value="b" * 64):
            with self.assertRaises(StorageError):
                self.manager.install(created_at=NOW)
        with self.db.snapshot() as reader:
            self.assertEqual(tuple(tuple(row) for row in reader.execute("SELECT * FROM tool_definitions ORDER BY rowid")), original)
        with self.assertRaises(ValueError):
            replace(self.installed, patch_binding=self.sources[1][1].binding)

    def test_explicit_profile_is_pure_logical_and_has_a_distinct_policy_identity(self):
        choice = {"model_id": "model", "thinking": False, "streaming": False}
        read = build_desktop_read_profile(self.binding, **choice, catalog=self.sources[0][1], policy_id=LOGICAL_POLICY_ID)
        before = self.dump()
        with patch.object(self.db, "transaction", side_effect=AssertionError("no database write")), \
                patch.object(self.db, "snapshot", side_effect=AssertionError("no database read")), \
                patch("httpx.AsyncClient", side_effect=AssertionError("no HTTP client")):
            profile = build_desktop_agent_profile(self.binding, **choice, catalog=self.installed)
        value = profile.document()
        self.assertEqual(self.dump(), before)
        self.assertEqual(value["version"], 2)
        self.assertNotIn("loop_policy", value)
        self.assertNotEqual(value["profile_id"], read.document()["profile_id"])
        self.assertEqual(value["model_binding"]["profile"]["capability_version"], AGENT_POLICY_ID)
        self.assertEqual(value["model_binding"]["profile"]["adapter_version"], "langchain_attempt_v1")
        self.assertEqual(value["capabilities"], ["process_execute", "workspace_read", "workspace_write"])
        self.assertEqual(value["tool_catalog"], self.installed.snapshot)
        self.assertEqual(value["actor_tools"], [{"provider_name": name, "tool": tool}
            for name, tool in sorted(self.installed.tools.items())])
        for field in ("capacity", "max_output_tokens", "timeout_seconds", "max_tool_calls", "role_instructions"):
            self.assertEqual(value[field], read.document()[field])
        with self.assertRaises(AdmissionDenied):
            build_desktop_agent_profile(self.binding, **choice, catalog=self.sources[0][1])


if __name__ == "__main__":
    unittest.main()
