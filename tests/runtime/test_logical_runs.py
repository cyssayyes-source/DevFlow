"""Real creation commits a loop-only Run; no SQL-created Run or graph start hook."""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import unittest
from unittest.mock import patch

from contracts.logical_run_v1 import decode_logical_request, encode_logical_request
from contracts.validation import ContractError, validate
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import PlanRequirements
from devflow.context.meter import ByteEstimatePolicy
from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.application.common.errors import AdmissionDenied
from devflow.context.ports import CapacityPolicy
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.models.ports import ModelBinding
from devflow.application.common.errors import IdempotencyConflict, StorageError
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.runtime.runs import RunCreationError, RunService
from devflow.tools.validation import canonical_bytes
from tests.runtime import test_profiled_runs
from tests.runtime.test_runs import NOW


class LogicalRunCreationTests(unittest.TestCase):
    def setUp(self):
        base = test_profiled_runs.ProfiledRunTests("test_queued_restart_and_configuration_update_preserve_original_profile")
        base.addCleanup = self.addCleanup
        base.setUp()
        self.f, self.health, self.legacy = base.f, base.health, base.profile
        old = self.legacy.document()
        model = old["model_binding"]["profile"] | {"adapter_version": "langchain_attempt_v1"}
        self.arguments = {key: old[key] for key in
            ("max_tool_calls", "max_output_tokens", "timeout_seconds", "streaming")}
        self.arguments.update(profile_id="trusted_logical", profile_version=1,
            graph_version=LOGICAL_RUN_GRAPH_VERSION, state_schema_version=LOGICAL_RUN_STATE_VERSION,
            provider_binding=self.f.binding,
            model_binding=ModelBinding(**(old["model_binding"] | {"profile": model})),
            catalog=old["tool_catalog"],
            actor_tools=tuple((entry["provider_name"], entry["tool"]) for entry in old["actor_tools"]),
            capabilities=frozenset(old["capabilities"]), capacity=CapacityPolicy(**old["capacity"]),
            estimate_policy=ByteEstimatePolicy(**(old["estimate_policy"] | {
                "profile_sha256": sha256(canonical_bytes(model)).hexdigest()})),
            requirements=decode_agent_document(canonical_bytes(old["requirements"]), expected_type=PlanRequirements),
            loop_policy=None)
        self.profile = FrozenRunProfile.create(**self.arguments)
        self.profiles = TrustedRunProfiles((self.profile,))
        self.request = {key: value for key, value in self.f.request.items() if key != "budget"} | {
            "contract_version": "logical-run.v1", "execution_limits": {"mode": "loop_only.v1", "max_loops": 4}}

    def create(self, *, request=None, profiles=None, key="logical-create"):
        return self.f.service.create_profiled("session", self.request if request is None else request,
            idempotency_key=key, profiles=self.profiles if profiles is None else profiles)

    def rows(self):
        with self.f.db.snapshot() as reader:
            return list(reader.iterdump())

    def test_creation_and_reopen_keep_only_original_logical_limits_and_profile(self):
        f = self.f
        f.source("source_one", content="first")
        f.source("source_two", content="second")
        self.request["source_message_ids"] = ["source_two", "source_one"]
        request = decode_logical_request(encode_logical_request(self.request))
        created = self.create(request=request)
        validate("common.schema.json", created, "Run", version=2)
        config = f.service.configuration(created["id"])
        policy = config["execution_policy"]
        self.assertEqual((config["schema_version"], policy["schema_version"]), (2, 2))
        self.assertNotIn("budget", config)
        self.assertNotIn("budget", policy)
        self.assertNotIn("loop_policy", config["runtime_profile"])
        self.assertEqual(config["execution_limits"], request["execution_limits"])
        self.assertEqual(policy["execution_limits"], request["execution_limits"])
        self.assertEqual(config["execution_policy_digest"], sha256(canonical_bytes(policy)).hexdigest())
        self.assertIsNone(config["deadline_at"])
        self.assertEqual(config["runtime_profile_hash"], self.profile.sha256)
        with f.db.snapshot() as reader:
            limits = read_run_limits(reader, created["id"])
            self.assertEqual((limits.mode, limits.max_loops, limits.budget, limits.deadline_at),
                             ("loop_only.v1", 4, None, None))
            stored = reader.execute("SELECT * FROM run_configurations").fetchone()
            self.assertIsNone(stored["budget_limits"])
            self.assertIsNone(stored["deadline_at"])
            receipt = reader.execute("SELECT * FROM command_receipts").fetchone()
            self.assertEqual(receipt["request_hash"], sha256(canonical_bytes(request)).hexdigest())
        inputs = f.service.input_snapshot(created["id"])
        self.assertEqual(inputs["trigger_message"]["content"], request["text"])
        self.assertEqual([source["id"] for source in inputs["source_messages"]], ["source_two", "source_one"])
        before = self.rows()
        reopened = RunService(SqliteDatabase(f.db.path), f.metadata, observe_root=f.observe, health=self.health)
        self.assertEqual(reopened.runtime_profile(created["id"]), self.profile)
        self.assertEqual(reopened.get(created["id"]), created)
        self.assertEqual(reopened.input_snapshot(created["id"]), inputs)
        self.assertEqual(self.rows(), before)
        for table in ("workspace_claims", "graph_segments", "model_steps", "model_attempts", "tool_calls"):
            self.assertEqual(f.count(table), 0, table)

    def test_receipt_replay_precedes_current_profile_and_limits_changes_conflict(self):
        f = self.f
        created = self.create()
        f.configurations.revoke("provider", expected_version=1)
        before = self.rows()
        with patch.object(f.service, "_observe_root", side_effect=AssertionError("No observation")), \
                patch.object(f.metadata, "read_artifact", side_effect=AssertionError("No artifact read")), \
                patch.object(TrustedRunProfiles, "select", side_effect=AssertionError("No profile selection")):
            self.assertEqual(self.create(profiles=TrustedRunProfiles(())), created)
            changed = deepcopy(self.request)
            changed["execution_limits"]["max_loops"] = 5
            with self.assertRaises(IdempotencyConflict):
                self.create(request=changed)
            with self.assertRaises(IdempotencyConflict):
                self.create(request=f.request)
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_original_profile_survives_current_provider_change_without_becoming_current(self):
        created = self.create()
        original = self.f.service.configuration(created["id"])
        self.f.configurations.register(replace(self.f.binding, config_version=2), expected_version=1)
        self.assertEqual(self.f.service.runtime_profile(created["id"]), self.profile)
        self.assertEqual(self.f.service.configuration(created["id"]), original)
        with self.assertRaisesRegex(RunCreationError, "PROVIDER_BINDING_REVOKED"):
            self.create(key="another")
        self.assertEqual(self.f.count("runs"), 1)

    def test_provider_and_request_are_rechecked_before_commit(self):
        f = self.f
        prepared = f.service.prepare_profiled("session", self.request, profile=self.profile)
        changed = deepcopy(self.request)
        changed["execution_limits"]["max_loops"] = 5
        with self.assertRaisesRegex(RunCreationError, "RUN_PREFLIGHT_REQUIRED"):
            f.service.create("session", changed, idempotency_key="changed", prepared=prepared)
        f.configurations.revoke("provider", expected_version=1)
        with self.assertRaisesRegex(RunCreationError, "PROVIDER_BINDING_REVOKED"):
            f.service.create("session", self.request, idempotency_key="revoked", prepared=prepared)
        self.assertEqual(f.count("runs"), 0)
        self.assertEqual(f.count("command_receipts"), 0)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_source_eligibility_and_original_tool_availability_remain_required(self):
        f = self.f
        f.source("foreign", "other_session")
        before = self.rows()
        for identifier in ("missing", "foreign"):
            with self.subTest(source=identifier), self.assertRaisesRegex(RunCreationError, "SOURCE_MESSAGE_NOT_ELIGIBLE"):
                self.create(request=self.request | {"source_message_ids": [identifier]})
        self.assertEqual(self.rows(), before)
        prepared = f.service.prepare_profiled("session", self.request, profile=self.profile)
        with f.db.transaction() as tx:
            f.metadata.set_availability(tx, f.tool, expected_revision=2, status="disabled",
                evidence_ref=f.evidence, occurred_at=NOW)
            tx.commit()
        before = self.rows()
        with self.assertRaisesRegex(RunCreationError, "TOOL_AVAILABILITY_CHANGED"):
            f.service.create("session", self.request, idempotency_key="disabled", prepared=prepared)
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.health.snapshot().status, "healthy")

    def test_failure_after_message_staging_rolls_back_every_creation_fact(self):
        f = self.f
        before = self.rows()
        original = f.service._messages.create

        def fail(tx, message):
            result = original(tx, message)
            limits = read_run_limits(tx, result["run_id"])
            self.assertEqual(limits.max_loops, 4)
            raise StorageError("logical creation fault")

        with patch.object(f.service._messages, "create", side_effect=fail), self.assertRaises(StorageError):
            self.create()
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.health.snapshot().status, "storage_fault")

    def test_invalid_request_and_mixed_profile_are_rejected_before_external_reads(self):
        f = self.f
        with patch.object(f.service, "_observe_root", side_effect=AssertionError("No observation")):
            for request, profiles in ((self.request, TrustedRunProfiles((self.legacy,))),
                                      (f.request, self.profiles)):
                with self.subTest(request=request), self.assertRaises(AdmissionDenied):
                    self.create(request=request, profiles=profiles)
            for request in (self.request | {"budget": f.request["budget"]},
                            {key: value for key, value in self.request.items() if key != "contract_version"},
                            self.request | {"execution_limits": {"mode": "loop_only.v1", "max_loops": True}}):
                with self.assertRaises(ContractError):
                    self.create(request=request)
            with self.assertRaisesRegex(RunCreationError, "RUN_PROFILE_LIMIT_MODE_MISMATCH"):
                f.prepare(self.request)
            with self.assertRaisesRegex(RunCreationError, "RUN_PROFILE_LIMIT_MODE_MISMATCH"):
                f.prepare(graph_version=LOGICAL_RUN_GRAPH_VERSION, state_schema_version=LOGICAL_RUN_STATE_VERSION)
        self.assertEqual(f.count("runs"), 0)

    def test_new_profile_factory_has_no_loop_policy_and_rejects_mixed_modes(self):
        value = self.profile.document()
        self.assertEqual(FrozenRunProfile.create(**self.arguments), self.profile)
        for change in ({"graph_version": "old-graph"}, {"state_schema_version": 3},
                       {"model_binding": ModelBinding(**self.legacy.document()["model_binding"])}):
            with self.subTest(change=change), self.assertRaises(AdmissionDenied):
                FrozenRunProfile.create(**(self.arguments | change))
        for change in ({"loop_policy": None}, {"version": 1}, {"version": True},
                       {"loop_policy": self.legacy.document()["loop_policy"]}):
            with self.subTest(change=change), self.assertRaises(AdmissionDenied):
                FrozenRunProfile(canonical_bytes(value | change))
        for change in ({"contract_version": "logical-run.v2"}, {"budget": self.f.request["budget"]},
                       {"execution_limits": {"mode": "loop_only.v1", "max_loops": 1.0}}):
            with self.assertRaises(AdmissionDenied):
                self.profile.check_request(self.request | change)
        self.profile.check_request(self.request | {"execution_limits": {"mode": "loop_only.v1", "max_loops": 1}})
        self.assertEqual(FrozenRunProfile(self.legacy.content), self.legacy)


if __name__ == "__main__":
    unittest.main()
