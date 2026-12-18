"""Explicit desktop compaction registration preserves prior modes and authority."""

from dataclasses import replace
from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from devflow.context.compaction_instruction import compaction_instruction
from devflow.application.context.compaction_automatic import CompactionPolicy
from devflow.runtime.desktop_profile_preset import (
    AGENT_POLICY_ID, COMPACTION_POLICY_ID, build_desktop_agent_profile,
)
from devflow.runtime.desktop_profiles import DesktopProfileProposal, DesktopProfileRegistry
from devflow.runtime.native_agent_catalog import NativeAgentCatalog
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.common.errors import StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.application.runs.profiles import TrustedRunProfiles
from devflow.runtime.runs import RunService
from tests.runtime.support import NOW, RuntimeFixture


class DesktopCompactionPolicyTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.manager = NativeAgentCatalog(self.db, self.store)
        self.installed = self.manager.install(created_at=NOW)
        self.original = self.registry(False)
        self.compacting = self.registry(True)
        self.proposal = DesktopProfileProposal("desktop_model", None, "openai",
            "https://EXAMPLE.invalid:443/v1/", "desktop_ref", "model_one", False, True)

    def registry(self, compaction):
        return DesktopProfileRegistry(self.db, self.health, self.lease, self.installed,
            self.manager.metadata, logical=True, compaction=compaction,
            clock=lambda: datetime(2026, 12, 9, tzinfo=timezone.utc))

    def dump(self):
        with self.db.snapshot() as reader:
            return tuple(reader.iterdump())

    @staticmethod
    def request(profile):
        document = profile.document()
        model = document["model_binding"]["profile"]
        return {"contract_version": "logical-run.v1", "text": "Inspect the workspace",
            "execution_mode": "controlled_local",
            "model": {key: model[key] for key in ("provider_id", "model_id", "api_profile")} | {
                "configuration_ref": document["provider_binding"]["config_id"]},
            "execution_limits": {"mode": "loop_only.v1", "max_loops": 2}}

    def test_empty_snapshot_and_registration_do_not_execute_or_enable_tools(self):
        before = self.dump()
        self.assertTrue(self.compacting.compaction)
        self.assertFalse(self.original.compaction)
        with self.assertRaises(AttributeError):
            self.compacting.compaction = False
        with patch("httpx.AsyncClient", side_effect=AssertionError("no HTTP client")), patch(
                "devflow.infrastructure.credentials.persistent.PersistentCredentialResolver.resolve",
                side_effect=AssertionError("no credential lookup")):
            self.assertEqual(self.compacting.snapshot(), TrustedRunProfiles(()))
            self.assertEqual(self.dump(), before)
            self.compacting.register(self.proposal, idempotency_key="register")
            self.assertEqual(len(self.compacting.snapshot().profiles), 1)
        with self.db.snapshot() as reader:
            for table in ("runs", "model_steps", "model_attempts", "tool_calls", "workspace_claims", "backend_owners"):
                self.assertEqual(reader.execute("SELECT count(*) FROM " + table).fetchone()[0], 0, table)
            self.assertEqual({row[0] for row in reader.execute("SELECT status FROM tool_availability")}, {"disabled"})

    def test_mode_switch_requires_explicit_cas_and_replay_preserves_old_bytes(self):
        receipt = self.original.register(self.proposal, idempotency_key="original")
        old = self.original.get(self.proposal.config_id).profile
        before = self.dump()
        with patch.object(self.compacting, "_catalog", side_effect=AssertionError("replay uses original receipt")):
            self.assertEqual(self.compacting.register(self.proposal, idempotency_key="original"), receipt)
            self.assertEqual(self.compacting.resolve_register(self.proposal, idempotency_key="original"), receipt)
        self.assertEqual(self.compacting.snapshot(), TrustedRunProfiles(()))
        self.assertEqual(self.original.snapshot(), TrustedRunProfiles((old,)))
        self.assertEqual(self.dump(), before)
        with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_VERSION_CONFLICT"):
            self.compacting.register(self.proposal, idempotency_key="cannot_upgrade_implicitly")
        current_proposal = replace(self.proposal, expected_version=1)
        updated = self.compacting.register(current_proposal, idempotency_key="explicit_compaction")
        current = self.compacting.get(self.proposal.config_id).profile
        self.assertEqual(updated.config_version, 2)
        self.assertNotEqual(current.sha256, old.sha256)
        self.assertEqual(current.document()["profile_id"], old.document()["profile_id"])
        before = self.dump()
        reopened = self.registry(True)
        self.assertEqual(reopened.snapshot(), TrustedRunProfiles((current,)))
        self.assertEqual(self.registry(False).snapshot(), TrustedRunProfiles(()))
        self.assertEqual(reopened.get(self.proposal.config_id, version=1).profile.content, old.content)
        self.assertEqual([record.profile.content for record in reopened.history(self.proposal.config_id)],
                         [old.content, current.content])
        self.assertEqual(self.original.register(current_proposal, idempotency_key="explicit_compaction"), updated)
        self.assertEqual(reopened.resolve_register(self.proposal, idempotency_key="original"), receipt)
        self.assertEqual(self.dump(), before)

    def test_preset_pins_state12_instruction_and_exact_original_tool_references(self):
        instruction = compaction_instruction()
        for provider in ("openai", "deepseek"):
            with self.subTest(provider=provider):
                proposal = replace(self.proposal, config_id=provider, provider_id=provider,
                                   thinking=provider == "deepseek")
                arguments = {"binding": proposal.binding(), "model_id": proposal.model_id,
                    "thinking": proposal.thinking, "streaming": proposal.streaming, "catalog": self.installed}
                default = build_desktop_agent_profile(**arguments)
                old = build_desktop_agent_profile(**arguments, compaction=False)
                self.assertEqual(default.content, old.content)
                original = old.document()
                self.assertEqual((original["version"], original["graph_version"], original["state_schema_version"]),
                    (2, LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION))
                self.assertEqual(original["model_binding"]["profile"]["capability_version"], AGENT_POLICY_ID)
                self.assertNotIn("compaction_policy", original)
                self.assertNotIn("compaction_instruction", original)
                profile = build_desktop_agent_profile(**arguments, compaction=True)
                document = profile.document()
                self.assertEqual((document["version"], document["graph_version"], document["state_schema_version"]),
                    (3, FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION))
                self.assertEqual(document["model_binding"]["profile"]["adapter_version"], "langchain_attempt_v1")
                self.assertEqual(document["model_binding"]["profile"]["capability_version"], COMPACTION_POLICY_ID)
                self.assertEqual(document["compaction_policy"], CompactionPolicy().document())
                self.assertEqual(document["compaction_instruction"],
                    {"version": instruction.version, "sha256": instruction.sha256})
                for field in ("actor_tools", "tool_catalog", "capabilities", "role_instructions",
                              "requirements", "capacity", "max_output_tokens", "timeout_seconds", "max_tool_calls"):
                    self.assertEqual(document[field], original[field], field)
                for absent in ("budget", "loop_policy", "deadline_at", "max_loops"):
                    self.assertNotIn(absent, document)
                profile.check_request(self.request(profile))

    def test_invalid_mode_and_readonly_catalog_cannot_enable_compaction(self):
        reads = NativeReadCatalog(self.db, self.store).install(created_at=NOW)
        before = self.dump()
        for value in (None, 0, 1, "true"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    self.registry(value)
                with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_INVALID"):
                    build_desktop_agent_profile(self.proposal.binding(), model_id=self.proposal.model_id,
                        thinking=False, streaming=True, catalog=self.installed, compaction=value)
        for catalog, logical in ((reads, True), (reads, False), (self.installed, False)):
            with self.subTest(catalog=type(catalog), logical=logical), self.assertRaises(ValueError):
                DesktopProfileRegistry(self.db, self.health, self.lease, catalog, self.manager.metadata,
                    logical=logical, compaction=True)
        self.assertEqual(self.dump(), before)

    def test_real_created_run_keeps_profile_and_blocks_active_replacement_or_revoke(self):
        self.compacting.register(self.proposal, idempotency_key="register")
        profile = self.compacting.get(self.proposal.config_id).profile
        with self.db.transaction() as tx:
            for tool in self.installed.tools.values():
                self.manager.metadata.set_availability(tx, tool, expected_revision=1, status="enabled",
                    evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        service = RunService(self.db, self.manager.metadata, observe_root=self.service._observe_root,
            health=self.health, patch_tools=tuple(self.installed.tools[name]
                for name in ("apply_patch", "write_file", "edit_file")),
            process_tools=(self.installed.tools["execute_process"],))
        request = self.request(profile)
        run = service.create_profiled("first", request, idempotency_key="create", profiles=self.compacting.snapshot())
        configuration = service.configuration(run["id"])
        self.assertEqual(configuration["runtime_profile"], profile.document())
        self.assertEqual(configuration["runtime_profile_hash"], profile.sha256)
        with self.db.snapshot() as reader:
            limits = read_run_limits(reader, run["id"])
            self.assertEqual((limits.max_loops, limits.budget, limits.deadline_at), (2, None, None))
            self.assertEqual(reader.execute("SELECT count(*) FROM model_steps").fetchone()[0], 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
        before = self.dump()
        for registry in (self.original, self.compacting):
            with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_IN_USE"):
                registry.register(replace(self.proposal, expected_version=1), idempotency_key="blocked")
            with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_IN_USE"):
                registry.revoke(self.proposal.config_id, expected_version=1, idempotency_key="blocked_revoke")
        self.assertEqual(service.create_profiled("first", request, idempotency_key="create",
            profiles=TrustedRunProfiles(())), run)
        self.assertEqual(self.dump(), before)

    def test_current_instruction_mismatch_refuses_selection_but_history_remains_readable(self):
        receipt = self.compacting.register(self.proposal, idempotency_key="original")
        original = self.compacting.get(self.proposal.config_id).profile
        changed = original.document()["compaction_instruction"] | {"sha256": "0" * 64}
        before = self.dump()
        with patch("devflow.application.runs.profiles._compaction_instruction", return_value=changed):
            self.assertEqual(self.compacting.get(self.proposal.config_id).profile.content, original.content)
            self.assertEqual(self.compacting.history(self.proposal.config_id)[0].profile.content, original.content)
            self.assertEqual(self.compacting.register(self.proposal, idempotency_key="original"), receipt)
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_INSTRUCTIONS_CHANGED"):
                self.compacting.snapshot()
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_corrupt_new_mode_is_validated_before_old_mode_filter(self):
        self.compacting.register(self.proposal, idempotency_key="register")
        with self.db.transaction() as tx:
            tx.execute("DROP TRIGGER immutable_desktop_profile_version")
            tx.execute("UPDATE desktop_profile_versions SET profile_document='{}'")
            tx.commit()
        before = self.dump()
        with self.assertRaisesRegex(StorageError, "DESKTOP_PROFILE_RECORD_CORRUPT"):
            self.original.snapshot()
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    def test_foreign_binding_faults_before_snapshot_and_operator_disable_is_preserved(self):
        tool = self.installed.tools["execute_process"]
        with self.db.transaction() as tx:
            self.manager.metadata.set_availability(tx, tool, expected_revision=1, status="disabled",
                evidence_ref=self.installed.snapshot["manifest_ref"], occurred_at=NOW)
            tx.commit()
        self.compacting.register(self.proposal, idempotency_key="register")
        before = self.dump()
        self.compacting.snapshot()
        self.assertEqual(self.manager.metadata.availability(tool)["revision"], 2)
        self.assertEqual(self.manager.metadata.availability(tool)["status"], "disabled")
        self.assertEqual(self.dump(), before)
        changed = replace(self.installed, process_binding=replace(self.installed.process_binding,
            implementation_digest="0" * 64))
        wrong = DesktopProfileRegistry(self.db, self.health, self.lease, changed, self.manager.metadata,
            logical=True, compaction=True)
        with self.assertRaisesRegex(StorageError, "DESKTOP_PROFILE_CATALOG_MISMATCH"):
            wrong.snapshot()
        self.assertEqual(self.dump(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")


if __name__ == "__main__":
    unittest.main()
