"""Explicit logical startup selects exact current profiles without changing history."""

from dataclasses import replace
import unittest

from tests.support.skills import skill_registry
from devflow.bootstrap import compose_execution_tools
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.runtime.desktop_execution import compose_desktop_execution
from devflow.runtime.desktop_profiles import DesktopProfileProposal
from devflow.runtime.desktop_readonly import prepare_desktop_readonly
from devflow.runtime.models import ModelProtocol
from devflow.application.common.errors import AdmissionDenied
from tests.runtime.support import NOW, RuntimeFixture


class LogicalDesktopPolicyTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()

    def dump(self):
        with self.db.snapshot() as reader:
            return tuple(reader.iterdump())

    def prepare(self, logical=True):
        return prepare_desktop_readonly(self.db, self.health, self.lease, self.store, logical=logical)

    def compose(self, options, registry=None):
        return compose_desktop_execution(options,
            tool_factory=compose_execution_tools, configurations=SqliteProviderConfigurations(self.db),
            skill_sources=skill_registry(self.db), database=self.db, health=self.health, lease=self.lease,
            store=self.store, protection=self.protection, saver=None, probe=None, observe_root=None, instance_id="original",
            profile_registry=registry)

    def test_explicit_mode_reopens_original_profile_without_reinterpreting_old_mode(self):
        options, registry = self.prepare()
        self.assertIs(options.model_protocol, ModelProtocol.ATTEMPT_V1)
        self.assertTrue(registry.logical)
        self.assertEqual(options.profiles.profiles, ())
        self.assertEqual(registry.catalog.snapshot["version"], 16)
        proposal = DesktopProfileProposal("logical", None, "openai", "https://example.invalid/v1",
            "opaque", "model", False, False)
        receipt = registry.register(proposal, idempotency_key="register")
        original = registry.get("logical").profile
        before = self.dump()
        reopened, current = self.prepare()
        self.assertEqual(reopened.profiles.profiles, (original,))
        self.assertEqual(current.resolve_register(proposal, idempotency_key="register"), receipt)
        legacy, old_registry = self.prepare(False)
        self.assertIs(legacy.model_protocol, ModelProtocol.GENERIC_V2)
        self.assertFalse(old_registry.logical)
        self.assertEqual(legacy.profiles.profiles, ())
        self.assertEqual(old_registry.get("logical").profile, original)
        self.assertEqual(self.dump(), before)
        with self.db.snapshot() as reader:
            for table in ("runs", "model_attempts", "tool_calls", "workspace_claims", "backend_owners"):
                self.assertEqual(reader.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)

    def test_mixed_owner_protocol_or_registry_refuses_before_registration(self):
        _, registry = self.prepare()
        registry.register(DesktopProfileProposal("logical", None, "deepseek", "https://example.invalid/v1",
            "opaque", "model", True, False), idempotency_key="register")
        options, registry = self.prepare()
        before = self.dump()
        wrong = replace(options, model_protocol=ModelProtocol.GENERIC_V2)
        with self.assertRaisesRegex(ValueError, "original registry"):
            self.compose(wrong, registry)
        with self.assertRaisesRegex(AdmissionDenied, "EXECUTION_PROFILE_UNSUPPORTED"):
            self.compose(wrong)
        with self.assertRaises(ValueError):
            replace(options, model_protocol="attempt_v1")
        with self.assertRaises(ValueError):
            self.prepare(1)
        self.assertEqual(self.dump(), before)

    def test_logical_restart_does_not_reenable_operator_disabled_tool(self):
        _, registry = self.prepare()
        tool = registry.catalog.tools["read_file"]
        with self.db.transaction() as tx:
            registry.metadata.set_availability(tx, tool, expected_revision=2, status="disabled",
                evidence_ref=registry.catalog.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        before = self.dump()
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_READONLY_TOOL_UNAVAILABLE"):
            self.prepare()
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")


if __name__ == "__main__":
    unittest.main()
