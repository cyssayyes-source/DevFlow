"""Explicit compaction profiles preserve logical limits and historical selection."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
import unittest

from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.context.meter import ByteEstimatePolicy
from devflow.application.context.compaction_automatic import COMPACTION_POLICY_ID, CompactionPolicy
from devflow.runtime.compaction_versions import COMPACTION_GRAPHS
from devflow.application.common.errors import AdmissionDenied
from devflow.agent.state.compaction_fallback import FALLBACK_GRAPH_VERSION, FALLBACK_STATE_VERSION
from devflow.context.ports import CapacityPolicy
from devflow.agent.state.logical_model import LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION
from devflow.application.models.ports import ModelBinding
from devflow.agent.state.role_preparation import ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION
from devflow.infrastructure.sqlite.repositories.accounting import read_run_limits
from devflow.application.runs.profiles import FrozenRunProfile, TrustedRunProfiles
from devflow.tools.validation import canonical_bytes
from tests.runtime.support import RuntimeFixture


class CompactionPolicyTests(unittest.TestCase):
    def test_policy_is_frozen_exact_and_round_trips_with_fresh_documents(self):
        policy = CompactionPolicy()
        self.assertEqual(policy.document(), {"policy_id": COMPACTION_POLICY_ID,
            "trigger_percent": 80, "retain_recent_groups": 4})
        self.assertEqual(CompactionPolicy.from_document(policy.document()), policy)
        changed = policy.document()
        changed["trigger_percent"] = 1
        self.assertEqual(policy.trigger_percent, 80)
        with self.assertRaises(FrozenInstanceError):
            policy.trigger_percent = 1
        for trigger, retained in ((1, 0), (100, 128)):
            self.assertEqual(CompactionPolicy.from_document(CompactionPolicy(trigger, retained).document()),
                             CompactionPolicy(trigger, retained))

    def test_policy_rejects_invalid_types_ranges_fields_and_versions(self):
        for name, values in (("trigger_percent", (True, 80.0, "80", None, 0, 101)),
                             ("retain_recent_groups", (False, 4.0, "4", None, -1, 129))):
            for value in values:
                with self.subTest(field=name, value=value), self.assertRaises(ValueError):
                    CompactionPolicy(**{name: value})
                with self.subTest(document_field=name, value=value), self.assertRaises(ValueError):
                    CompactionPolicy.from_document(CompactionPolicy().document() | {name: value})
        valid = CompactionPolicy().document()
        malformed = [None, [], {}, valid | {"target_percent": 50}, valid | {"policy_id": "formal-history-auto.v2"}]
        malformed.extend({key: value for key, value in valid.items() if key != missing} for missing in valid)
        for document in malformed:
            with self.subTest(document=document), self.assertRaises(ValueError):
                CompactionPolicy.from_document(document)


class CompactionProfileTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.model_profile = {"provider_id": "openai", "model_id": "offline",
            "api_profile": "openai.responses.v1", "config_version": 1,
            "adapter_version": "langchain_attempt_v1", "capability_version": "compaction-profile-test-v1"}
        self.arguments = dict(profile_id="compaction", profile_version=1, provider_binding=self.binding,
            model_binding=ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.model_profile),
            catalog=self.catalog, actor_tools=(), capabilities=frozenset(), graph_version=FALLBACK_GRAPH_VERSION,
            state_schema_version=FALLBACK_STATE_VERSION, max_tool_calls=4, max_output_tokens=1000,
            timeout_seconds=10, streaming=False, capacity=CapacityPolicy(20000, 18000, 1000, 1000),
            estimate_policy=ByteEstimatePolicy(sha256(canonical_bytes(self.model_profile)).hexdigest(),
                "fixture-v1", 1, 1024, 32, 64),
            requirements=PlanRequirements(frozenset({"explain"}),
                (AcceptanceCriterion("coherent", "semantic", "original_request"),), frozenset(), frozenset(), 4),
            loop_policy=None, compaction_policy=CompactionPolicy())
        self.profile = FrozenRunProfile.create(**self.arguments)
        self.request = {"contract_version": "logical-run.v1", "text": "Explain the original request",
            "execution_mode": "controlled_local",
            "model": {key: self.model_profile[key] for key in ("provider_id", "model_id", "api_profile")} | {
                "configuration_ref": self.binding.config_id},
            "execution_limits": {"mode": "loop_only.v1", "max_loops": 5}}

    def test_explicit_v3_keeps_complete_profile_and_old_v2_bytes(self):
        document = self.profile.document()
        self.assertEqual(document["version"], 3)
        self.assertEqual(document["compaction_policy"], CompactionPolicy().document())
        self.assertNotIn("loop_policy", document)
        self.assertEqual(FrozenRunProfile(self.profile.content), self.profile)
        old = FrozenRunProfile.create(**(self.arguments | {"compaction_policy": None,
            "graph_version": LOGICAL_RUN_GRAPH_VERSION, "state_schema_version": LOGICAL_RUN_STATE_VERSION}))
        expected = deepcopy(document)
        expected.update(version=2, graph_version=LOGICAL_RUN_GRAPH_VERSION,
                        state_schema_version=LOGICAL_RUN_STATE_VERSION)
        del expected["compaction_policy"]
        del expected["compaction_instruction"]
        self.assertEqual(old.content, canonical_bytes(expected))
        self.assertEqual(FrozenRunProfile(old.content).content, old.content)
        old.check_request(self.request)

    def test_create_rejects_implicit_compaction_and_wrong_graph_adapter_or_policy(self):
        changes = ({"compaction_policy": None}, {"compaction_policy": {}},
            {"loop_policy": LoopPolicy("fixture", 1, 20, 3, 3, 3, 3, 3, 3)},
            {"graph_version": LOGICAL_RUN_GRAPH_VERSION, "state_schema_version": LOGICAL_RUN_STATE_VERSION},
            {"graph_version": "another-graph"}, {"state_schema_version": 11})
        for change in changes:
            with self.subTest(change=change), self.assertRaises(AdmissionDenied):
                FrozenRunProfile.create(**(self.arguments | change))
        wrong = self.model_profile | {"adapter_version": "langchain_models_v1"}
        with self.assertRaises(AdmissionDenied):
            FrozenRunProfile.create(**(self.arguments | {
                "model_binding": replace(self.arguments["model_binding"], profile=wrong),
                "estimate_policy": replace(self.arguments["estimate_policy"],
                    profile_sha256=sha256(canonical_bytes(wrong)).hexdigest())}))

    def test_documents_reject_policy_omission_extra_fields_and_mixed_versions(self):
        original = self.profile.document()
        documents = [original | {"version": version} for version in (True, 1, 2, 4)]
        documents.extend(original | {"compaction_policy": value} for value in
            (None, {}, CompactionPolicy().document() | {"target_percent": 60},
             CompactionPolicy().document() | {"trigger_percent": True},
             CompactionPolicy().document() | {"retain_recent_groups": 4.0}))
        documents.append({key: value for key, value in original.items() if key != "compaction_policy"})
        documents.append(original | {"loop_policy": {}})
        for document in documents:
            with self.subTest(document=document), self.assertRaises(AdmissionDenied):
                FrozenRunProfile(canonical_bytes(document))

    def test_legacy_budget_profile_rejects_all_logical_graph_names(self):
        for graph, version in (*COMPACTION_GRAPHS, (LOGICAL_RUN_GRAPH_VERSION, LOGICAL_RUN_STATE_VERSION),
                               (ROLE_PREPARATION_GRAPH_VERSION, ROLE_PREPARATION_STATE_VERSION)):
            with self.subTest(graph=graph), self.assertRaises(AdmissionDenied):
                FrozenRunProfile.create(**(self.arguments | {"compaction_policy": None,
                    "loop_policy": LoopPolicy("fixture", 1, 20, 3, 3, 3, 3, 3, 3),
                    "graph_version": graph, "state_schema_version": version}))

    def test_selection_and_creation_do_not_upgrade_an_ambiguous_or_foreign_profile(self):
        self.profile.check_request(self.request)
        creation = {key: self.arguments[key] for key in
                    ("catalog", "graph_version", "state_schema_version", "capabilities")}
        creation["binding"] = self.binding
        self.profile.check_creation(self.request, **creation)
        registry = TrustedRunProfiles((self.profile,))
        self.assertEqual(registry.select(self.request["model"]), self.profile)
        other = FrozenRunProfile.create(**(self.arguments | {"compaction_policy": None,
            "graph_version": LOGICAL_RUN_GRAPH_VERSION, "state_schema_version": LOGICAL_RUN_STATE_VERSION}))
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_AMBIGUOUS"):
            TrustedRunProfiles((other, self.profile)).select(self.request["model"])
        for change in ({"budget": {}}, {"contract_version": "logical-run.v2"},
                       {"execution_limits": {"mode": "loop_only.v1", "max_loops": True}},
                       {"model": self.request["model"] | {"configuration_ref": "other"}}):
            with self.subTest(change=change), self.assertRaises(AdmissionDenied):
                self.profile.check_request(self.request | change)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_CREATION_MISMATCH"):
            self.profile.check_creation(self.request, **(creation | {"state_schema_version": 11}))

    def test_real_creation_retains_profile_and_original_logical_configuration(self):
        profiles = TrustedRunProfiles((self.profile,))
        result = self.service.create_profiled("first", self.request, idempotency_key="compaction", profiles=profiles)
        configuration = self.service.configuration(result["id"])
        self.assertEqual(configuration["schema_version"], 2)
        self.assertEqual(configuration["runtime_profile"], self.profile.document())
        self.assertEqual(configuration["runtime_profile_hash"], self.profile.sha256)
        self.assertEqual(self.service.runtime_profile(result["id"]), self.profile)
        self.assertNotIn("budget", configuration)
        with self.db.snapshot() as reader:
            limits = read_run_limits(reader, result["id"])
            self.assertEqual((limits.mode, limits.max_loops, limits.budget, limits.deadline_at),
                             ("loop_only.v1", 5, None, None))
            self.assertEqual(reader.execute("SELECT count(*) FROM model_steps").fetchone()[0], 0)
            self.assertEqual(reader.execute("SELECT count(*) FROM model_attempts").fetchone()[0], 0)
        self.assertEqual(self.service.create_profiled("first", self.request, idempotency_key="compaction",
            profiles=TrustedRunProfiles(())), result)

    def test_historical_compactor_instruction_is_preserved_but_refuses_new_execution(self):
        value = self.profile.document()
        value["compaction_instruction"]["sha256"] = "0" * 64
        historical = FrozenRunProfile(canonical_bytes(value))
        self.assertEqual(historical.document()["compaction_instruction"], value["compaction_instruction"])
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_INSTRUCTIONS_CHANGED"):
            historical.require_current_instructions()
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_INSTRUCTIONS_CHANGED"):
            TrustedRunProfiles((historical,)).select(self.request["model"])
