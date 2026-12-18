"""Explicit combined startup and dynamic selection preserve original profiles."""

from dataclasses import replace
import unittest

from tests.support.skills import skill_registry
from devflow.bootstrap import compose_execution_tools
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.runtime.desktop_agent import prepare_desktop_agent
from devflow.runtime.desktop_execution import compose_desktop_execution
from devflow.runtime.desktop_profiles import DesktopProfileProposal, DesktopProfileRegistry
from devflow.runtime.desktop_readonly import prepare_desktop_readonly
from devflow.runtime.native_agent_catalog import NativeAgentCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.errors import StorageError
from tests.runtime.support import NOW, RuntimeFixture


class DesktopAgentPolicyTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()

    def dump(self):
        with self.db.snapshot() as reader:
            return tuple(reader.iterdump())

    def prepare(self):
        return prepare_desktop_agent(self.db, self.health, self.lease, self.store)

    def proposal(self, version=None):
        return DesktopProfileProposal("choice", version, "openai", "https://example.invalid/v1",
            "opaque", "model", False, False)

    def test_mode_switch_requires_new_cas_registration_and_preserves_original_receipt(self):
        _, reads = prepare_desktop_readonly(self.db, self.health, self.lease, self.store, logical=True)
        receipt = reads.register(self.proposal(), idempotency_key="original")
        original = reads.get("choice").profile
        options, agent = self.prepare()
        self.assertEqual(options.profiles.profiles, ())
        before = self.dump()
        self.assertEqual(agent.register(self.proposal(), idempotency_key="original"), receipt)
        self.assertEqual(agent.get("choice").profile, original)
        self.assertEqual(self.dump(), before)
        self.assertEqual(agent.snapshot().profiles, ())
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_VERSION_CONFLICT"):
            agent.register(self.proposal(), idempotency_key="not_an_upgrade")
        updated = agent.register(self.proposal(1), idempotency_key="explicit_agent")
        combined = agent.get("choice").profile
        self.assertEqual(updated.config_version, 2)
        self.assertEqual(combined.document()["model_binding"]["profile"]["capability_version"], "desktop-agent-logical-v1")
        self.assertEqual(agent.snapshot().profiles, (combined,))
        self.assertEqual(reads.snapshot().profiles, ())
        self.assertEqual(reads.get("choice", version=1).profile, original)
        self.assertEqual(agent.history("choice")[0].profile, original)
        before = self.dump()
        reopened, registry = self.prepare()
        self.assertEqual(reopened.profiles.profiles, (combined,))
        self.assertEqual(registry.resolve_register(self.proposal(), idempotency_key="original"), receipt)
        self.assertEqual(self.dump(), before)
        with self.db.snapshot() as reader:
            for table in ("runs", "model_attempts", "tool_calls", "workspace_claims", "backend_owners"):
                self.assertEqual(reader.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)

    def test_first_activation_is_combined_only_and_restart_preserves_operator_revoke(self):
        options, registry = self.prepare()
        self.assertIs(options.agent_catalog, registry.catalog)
        with self.db.snapshot() as reader:
            rows = reader.execute("SELECT tool_id,version,status,revision FROM tool_availability ORDER BY tool_id,version").fetchall()
            combined = {(tool["tool_id"], tool["version"]) for tool in registry.catalog.tools.values()}
            self.assertEqual(sum((row[0], row[1]) in combined for row in rows), 5)
            for tool_id, version, status, revision in rows:
                self.assertEqual((status, revision), ("enabled", 2) if (tool_id, version) in combined else ("disabled", 1))
        tool = registry.catalog.tools["execute_process"]
        with self.db.transaction() as tx:
            registry.metadata.set_availability(tx, tool, expected_revision=2, status="revoked",
                evidence_ref=registry.catalog.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        before = self.dump()
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_AGENT_TOOL_UNAVAILABLE"):
            self.prepare()
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_mixed_registry_and_tampered_process_binding_reject_before_owner_creation(self):
        options, agent = self.prepare()
        _, reads = prepare_desktop_readonly(self.db, self.health, self.lease, self.store, logical=True)
        before = self.dump()
        with self.assertRaisesRegex(ValueError, "original registry"):
            compose_desktop_execution(options,
                tool_factory=compose_execution_tools, configurations=SqliteProviderConfigurations(self.db),
                skill_sources=skill_registry(self.db), database=self.db, health=self.health, lease=self.lease,
                store=self.store, protection=self.protection, saver=None, probe=None, observe_root=None,
                instance_id="original", profile_registry=reads)
        with self.assertRaises(ValueError):
            DesktopProfileRegistry(self.db, self.health, self.lease, agent.catalog, agent.metadata)
        changed = replace(agent.catalog, process_binding=replace(agent.catalog.process_binding,
            implementation_digest="0" * 64))
        bad = DesktopProfileRegistry(self.db, self.health, self.lease, changed, agent.metadata, logical=True)
        with self.assertRaisesRegex(StorageError, "DESKTOP_PROFILE_CATALOG_MISMATCH"):
            bad.snapshot()
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    def test_preexisting_disable_prevents_partial_initial_activation(self):
        manager = NativeAgentCatalog(self.db, self.store)
        catalog = manager.install(created_at=NOW)
        with self.db.transaction() as tx:
            manager.metadata.set_availability(tx, catalog.tools["apply_patch"], expected_revision=1,
                status="disabled", evidence_ref=catalog.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        before = self.dump()
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_AGENT_TOOL_UNAVAILABLE"):
            self.prepare()
        self.assertEqual(self.dump(), before)
        self.assertTrue(all(manager.metadata.availability(tool)["status"] == "disabled" for tool in catalog.tools.values()))


if __name__ == "__main__":
    unittest.main()
