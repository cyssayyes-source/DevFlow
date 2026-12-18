"""Original runtime settings commit with the queued Run and its receipt."""

from dataclasses import replace
from hashlib import sha256
import unittest
from unittest.mock import patch

from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.context.meter import ByteEstimatePolicy
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.runtime.health import HealthGate
from devflow.application.common.errors import AdmissionDenied
from devflow.context.ports import CapacityPolicy
from devflow.application.models.ports import ModelBinding
from devflow.application.common.errors import StorageError
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunCreationError, RunService
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_runs


class ProfiledRunTests(unittest.TestCase):
    def setUp(self):
        self.f = test_runs.RunCreationTests("test_creation_commits_message_input_config_events_and_receipt")
        self.f.addCleanup = self.addCleanup
        self.f.setUp()
        f = self.f
        self.health = HealthGate()
        self.health.finish_reconcile(0)
        f.service = RunService(f.db, f.metadata, observe_root=f.observe, health=self.health)
        model_profile = {"provider_id": "openai", "model_id": "offline-test", "api_profile": "openai.responses.v1",
                         "config_version": 1, "adapter_version": "profile-test-v1", "capability_version": "text-v1"}
        self.profile = FrozenRunProfile.create(profile_id="trusted_test", profile_version=1,
            provider_binding=f.binding, model_binding=ModelBinding(f.binding.endpoint, f.binding.credential_ref, model_profile),
            catalog=f.catalog, actor_tools=(("read", f.tool),), capabilities=frozenset({"read"}),
            graph_version="profile-test-v1", state_schema_version=3, max_tool_calls=1,
            max_output_tokens=1000, timeout_seconds=10, streaming=False,
            capacity=CapacityPolicy(100000, 90000, 1000, 1000),
            estimate_policy=ByteEstimatePolicy(sha256(canonical_bytes(model_profile)).hexdigest(), "test-v1", 1, 1024, 32, 64),
            requirements=PlanRequirements(frozenset({"task"}), (AcceptanceCriterion("done", "semantic", "trigger"),),
                frozenset(), frozenset(), 4), loop_policy=LoopPolicy("test", 1, 10, 3, 3, 3, 3, 3, 3))
        self.profiles = TrustedRunProfiles((self.profile,))

    def create(self, profiles=None):
        return self.f.service.create_profiled("session", self.f.request, idempotency_key="profiled",
                                              profiles=self.profiles if profiles is None else profiles)

    def test_queued_restart_and_configuration_update_preserve_original_profile(self):
        f = self.f
        run = self.create()
        before = f.service.configuration(run["id"])
        self.assertEqual(before["runtime_profile_hash"], self.profile.sha256)
        self.assertEqual(before["runtime_profile"], self.profile.document())
        reopened = RunService(SqliteDatabase(f.db.path), f.metadata, observe_root=f.observe, health=self.health)
        self.assertEqual(reopened.runtime_profile(run["id"]), self.profile)
        f.configurations.register(replace(f.binding, config_version=2), expected_version=1)
        self.assertEqual(reopened.runtime_profile(run["id"]), self.profile)
        self.assertEqual(reopened.configuration(run["id"]), before)
        self.assertEqual(reopened.get(run["id"])["status"], "queued")
        for table in ("workspace_claims", "graph_segments", "model_attempts", "tool_calls"):
            self.assertEqual(f.count(table), 0, table)

    def test_receipt_precedes_removed_preset_and_revocation_without_external_io(self):
        f = self.f
        created = self.create()
        f.configurations.revoke("provider", expected_version=1)
        with patch.object(f.service, "_observe_root", side_effect=AssertionError("No new observation")), \
                patch.object(f.metadata, "read_artifact", side_effect=AssertionError("No new artifact read")), \
                patch.object(TrustedRunProfiles, "select", side_effect=AssertionError("No new profile selection")):
            self.assertEqual(self.create(TrustedRunProfiles(())), created)
        self.assertEqual(f.count("runs"), 1)
        self.assertEqual(f.count("command_receipts"), 1)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_revocation_after_preflight_cannot_commit_a_profiled_run(self):
        f = self.f
        prepared = f.service.prepare_profiled("session", f.request, profile=self.profile)
        f.configurations.revoke("provider", expected_version=1)
        with self.assertRaisesRegex(RunCreationError, "PROVIDER_BINDING_REVOKED"):
            f.service.create("session", f.request, idempotency_key="profiled", prepared=prepared)
        self.assertEqual(f.count("runs"), 0)
        self.assertEqual(f.count("run_configurations"), 0)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_creation_failure_rolls_back_profile_and_all_related_facts(self):
        f = self.f
        original = f.service._messages.create

        def fail_after_write(tx, value):
            original(tx, value)
            row = tx.execute("SELECT config_snapshot FROM run_configurations").fetchone()
            self.assertIn(self.profile.sha256, row[0])
            raise StorageError("Failed after original profile and trigger were staged")

        with patch.object(f.service._messages, "create", side_effect=fail_after_write):
            with self.assertRaises(StorageError):
                self.create()
        for table in ("runs", "run_configurations", "messages", "run_events", "run_inputs", "command_receipts"):
            self.assertEqual(f.count(table), 0, table)
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    def test_unknown_selection_and_stale_instruction_fail_before_observation(self):
        f = self.f
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_UNAVAILABLE"):
            self.create(TrustedRunProfiles(()))
        raw = self.profile.document()
        raw["role_instructions"]["actor"]["sha256"] = "0" * 64
        historical = FrozenRunProfile(canonical_bytes(raw))
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_INSTRUCTIONS_CHANGED"):
            self.create(TrustedRunProfiles((historical,)))
        self.assertEqual(f.observations, 0)
        self.assertEqual(f.count("runs"), 0)

    def test_legacy_run_has_no_implicit_current_profile(self):
        run = self.f.create()
        with self.assertRaisesRegex(RunCreationError, "RUN_PROFILE_REQUIRED"):
            self.f.service.runtime_profile(run["id"])
        self.assertEqual(self.f.service.get(run["id"])["status"], "queued")

    def test_application_rebuilds_only_a_profile_bound_to_its_run_configuration(self):
        from devflow.application.runs.profiles import FrozenRunProfile as ApplicationRunProfile

        run = self.create()
        configuration = self.f.service.configuration(run["id"])
        self.assertEqual(ApplicationRunProfile.from_run_configuration(configuration), self.profile)
        for key, mutation in (
            ("runtime_profile_hash", "0" * 64),
            ("catalog", {"catalog_id": "other_catalog"}),
            ("graph_version", "other_graph"),
        ):
            changed = dict(configuration, **{key: mutation})
            with self.subTest(key=key), self.assertRaisesRegex(RunCreationError, "RUN_PROFILE_MISMATCH"):
                ApplicationRunProfile.from_run_configuration(changed)

    def test_application_rejects_missing_persisted_profile(self):
        from devflow.application.runs.profiles import FrozenRunProfile as ApplicationRunProfile

        with self.assertRaisesRegex(RunCreationError, "RUN_PROFILE_REQUIRED"):
            ApplicationRunProfile.from_run_configuration({"schema_version": 1})


if __name__ == "__main__":
    unittest.main()
