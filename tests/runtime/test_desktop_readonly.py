"""The explicit packaged startup policy preserves later operator decisions."""

import unittest

from tests.support.skills import skill_registry
from devflow.bootstrap import compose_execution_tools
from devflow.infrastructure.credentials.persistent import SqliteProviderConfigurations
from devflow.runtime.desktop_profiles import DesktopProfileProposal
from devflow.runtime.desktop_readonly import prepare_desktop_readonly
from devflow.application.common.errors import AdmissionDenied
from tests.runtime.support import NOW, RuntimeFixture


class DesktopReadonlyTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()

    def prepare(self):
        return prepare_desktop_readonly(self.db, self.health, self.lease, self.store)

    def dump(self):
        with self.db.snapshot() as connection:
            return tuple(connection.iterdump())

    def test_empty_install_enables_only_packaged_reads_once_and_reopens_original_profile(self):
        options, registry = self.prepare()
        self.assertEqual(options.profiles.profiles, ())
        self.assertEqual({binding.operation for binding in options.bindings},
                         {"list_files", "read_file", "search_text"})
        for tool in registry.catalog.tools.values():
            self.assertEqual((registry.metadata.availability(tool)["status"],
                              registry.metadata.availability(tool)["revision"]), ("enabled", 2))
        proposal = DesktopProfileProposal("choice", None, "deepseek", "https://example.invalid/v1",
                                          "opaque_ref", "model", True, True)
        receipt = registry.register(proposal, idempotency_key="register")
        before = self.dump()
        reopened, current = self.prepare()
        self.assertEqual(before, self.dump())
        self.assertEqual(reopened.bindings, options.bindings)
        self.assertEqual(reopened.profiles.profiles, (current.get("choice").profile,))
        self.assertEqual(current.resolve_register(proposal, idempotency_key="register"), receipt)
        with self.db.snapshot() as reader:
            for table in ("runs", "model_attempts", "tool_calls", "workspace_claims"):
                self.assertEqual(reader.execute("SELECT count(*) FROM " + table).fetchone()[0], 0)

    def test_restart_refuses_later_disable_and_revocation_without_reenabling(self):
        _, registry = self.prepare()
        tools = tuple(registry.catalog.tools.values())
        for index, status in enumerate(("disabled", "revoked")):
            with self.subTest(status=status):
                tool = tools[index]
                state = registry.metadata.availability(tool)
                with self.db.transaction() as tx:
                    registry.metadata.set_availability(tx, tool, expected_revision=state["revision"],
                        status=status, evidence_ref=state["evidence_ref"], occurred_at=NOW)
                    tx.commit()
                before = self.dump()
                with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_READONLY_TOOL_UNAVAILABLE"):
                    self.prepare()
                self.assertEqual(before, self.dump())
                self.assertEqual(self.health.snapshot().status, "healthy")

    def test_empty_options_without_dynamic_registry_are_not_execution_configuration(self):
        from devflow.runtime.desktop_execution import compose_desktop_execution
        options, _ = self.prepare()
        with self.assertRaisesRegex(ValueError, "Empty profiles require"):
            compose_desktop_execution(options,
                tool_factory=compose_execution_tools, configurations=SqliteProviderConfigurations(self.db),
                skill_sources=skill_registry(self.db), database=self.db, health=self.health, lease=self.lease,
                store=self.store, protection=self.protection, saver=None, probe=None, observe_root=None,
                instance_id="instance")


if __name__ == "__main__":
    unittest.main()
