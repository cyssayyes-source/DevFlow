"""Trusted presets retain exact configuration without granting execution."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from hashlib import sha256
import unittest
from unittest.mock import patch

from contracts.validation import loads
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.agent.role_instructions import role_instruction
from devflow.context.meter import ByteEstimatePolicy
from devflow.infrastructure.models.documents import MODEL_SCHEMA_URI
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.context.ports import CapacityPolicy
from devflow.application.common.credentials import ProviderBinding
from devflow.application.models.ports import ModelBinding
from devflow.application.runs.profiles import FrozenRunProfile, MAX_PROFILE_BYTES, TrustedRunProfiles
from devflow.tools.validation import canonical_bytes
from tests.runtime.support import NOW, RuntimeFixture


class RunProfileTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        installed = NativeReadCatalog(self.db, self.store).install(created_at=NOW)
        self.catalog, self.tool = installed.snapshot, installed.tools["read_file"]
        self.model_profile = {"provider_id": "openai", "model_id": "offline",
            "api_profile": "openai.responses.v1", "config_version": 1,
            "adapter_version": "run-profile-test-v1", "capability_version": "native-read-v1"}
        self.model = ModelBinding(self.binding.endpoint, self.binding.credential_ref, self.model_profile)
        self.requirements = PlanRequirements(frozenset({"explain"}),
            (AcceptanceCriterion("coherent", "semantic", "original_request"),),
            frozenset(), frozenset({"workspace_read"}), 4)
        self.arguments = dict(profile_id="read_only", profile_version=1,
            provider_binding=self.binding, model_binding=self.model, catalog=self.catalog,
            actor_tools=(("read_note", self.tool),), capabilities=frozenset({"workspace_read"}),
            graph_version="run-profile-test-v1", state_schema_version=3, max_tool_calls=16,
            max_output_tokens=1000, timeout_seconds=10, streaming=False,
            capacity=CapacityPolicy(20000, 18000, 1000, 1000),
            estimate_policy=ByteEstimatePolicy(sha256(canonical_bytes(self.model_profile)).hexdigest(),
                "fixture-v1", 1, 1024, 32, 64),
            requirements=self.requirements, loop_policy=LoopPolicy("fixture", 1, 20, 3, 3, 3, 3, 3, 3))
        self.profile = FrozenRunProfile.create(**self.arguments)
        self.selection = {key: self.model_profile[key] for key in ("provider_id", "model_id", "api_profile")}
        self.selection["configuration_ref"] = self.binding.config_id
        self.request = {"model": self.selection, "execution_mode": "controlled_local",
            "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 100000,
                "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                "deadline_seconds": 600, "max_graph_steps": 30}}

    def changed(self, **changes):
        return FrozenRunProfile.create(**(self.arguments | changes))

    def from_document(self, value):
        return FrozenRunProfile(canonical_bytes(value))

    def test_canonical_snapshot_owns_original_inputs_and_returns_fresh_documents(self):
        original = self.profile.content
        digest = self.profile.sha256
        self.catalog["version"] = 99
        self.tool["version"] = 99
        self.model_profile["model_id"] = "different"
        document = self.profile.document()
        document["capacity"]["max_output_tokens"] = 1
        document["role_instructions"]["actor"]["sha256"] = "0" * 64
        self.assertEqual(self.profile.content, original)
        self.assertEqual(self.profile.sha256, digest)
        self.assertEqual(digest, sha256(original).hexdigest())
        self.assertEqual(self.profile.document(), loads(original))
        self.assertEqual(FrozenRunProfile(original), self.profile)
        with self.assertRaises(FrozenInstanceError):
            self.profile.content = b"{}"
        with self.assertRaises(AdmissionDenied):
            FrozenRunProfile(bytearray(original))

    def test_agent_codecs_preserve_requirements_and_loop_policy(self):
        document = self.profile.document()
        self.assertEqual(decode_agent_document(canonical_bytes(document["requirements"]),
            expected_type=PlanRequirements), self.requirements)
        self.assertEqual(decode_agent_document(canonical_bytes(document["loop_policy"]),
            expected_type=LoopPolicy), self.arguments["loop_policy"])
        with self.assertRaises(AdmissionDenied):
            self.changed(requirements=replace(self.requirements, goal_ids={"explain"}))
        with self.assertRaises(AdmissionDenied):
            self.changed(requirements=replace(self.requirements, available_capabilities=frozenset({"write"})))

    def test_current_instruction_gate_does_not_prevent_historical_read(self):
        document = self.profile.document()
        expected = {role: {"version": role_instruction(role).version,
            "sha256": role_instruction(role).sha256, "expected_schema": role_instruction(role).expected_schema}
            for role in ("planner", "actor", "evaluator", "reporter")}
        self.assertEqual(document["role_instructions"], expected)
        self.profile.require_current_instructions()
        with patch("devflow.application.runs.profiles.role_instruction", side_effect=lambda role:
                   replace(role_instruction(role), version="next-v1", sha256="0" * 64)):
            self.assertEqual(FrozenRunProfile(self.profile.content).document(), document)
            with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_INSTRUCTIONS_CHANGED"):
                self.profile.require_current_instructions()
        document["role_instructions"]["actor"]["sha256"] = "0" * 64 + "\n"
        with self.assertRaises(AdmissionDenied):
            self.from_document(document)

    def test_document_rejects_unknown_missing_noncanonical_and_oversize_data(self):
        for key in ("version", "provider_binding", "requirements", "role_instructions"):
            with self.subTest(missing=key):
                document = self.profile.document()
                del document[key]
                with self.assertRaises(AdmissionDenied):
                    self.from_document(document)
        paths = [(), ("provider_binding",), ("model_binding",), ("model_binding", "profile"),
            ("capacity",), ("estimate_policy",), ("requirements", "value"),
            ("loop_policy", "value"), ("actor_tools", 0), ("actor_tools", 0, "tool"),
            ("role_instructions", "actor")]
        for path in paths:
            with self.subTest(unknown=path):
                document = self.profile.document()
                item = document
                for key in path:
                    item = item[key]
                item["unexpected"] = True
                with self.assertRaises(AdmissionDenied):
                    self.from_document(document)
        for raw in (b" " + self.profile.content, self.profile.content + b"\n", b"{}", b"[]",
                    b'{"version":1,"version":1}', b"x" * (MAX_PROFILE_BYTES + 1), b"\xff"):
            with self.subTest(raw_length=len(raw)), self.assertRaises(AdmissionDenied):
                FrozenRunProfile(raw)

    def test_exact_scalar_types_and_limits_are_enforced(self):
        changes = {"profile_version": (True, 1.0, 0), "state_schema_version": (True, 1.0, 0),
            "max_tool_calls": (True, 1.0, 0, 129), "max_output_tokens": (True, 1.0, 0, 1001),
            "timeout_seconds": (True, 1.0, 0, 3601), "streaming": (0, 1, "false"),
            "capabilities": ({"workspace_read"}, ["workspace_read"]),
            "actor_tools": ([("read_note", self.tool)], (["read_note", self.tool],))}
        for key, values in changes.items():
            for value in values:
                with self.subTest(field=key, value=value), self.assertRaises(AdmissionDenied):
                    self.changed(**{key: value})
        for path in (("tool_catalog", "version"), ("actor_tools", 0, "tool", "version"),
                     ("model_binding", "profile", "config_version"), ("capacity", "context_tokens")):
            document = self.profile.document()
            target = document
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = float(target[path[-1]])
            with self.subTest(path=path), self.assertRaises(AdmissionDenied):
                self.from_document(document)

    def test_provider_model_capacity_and_estimate_are_exactly_bound(self):
        for change in (dict(endpoint="https://other.invalid/v1"), dict(credential_ref="other"),
                       dict(thinking=True), dict(profile=self.model_profile | {"config_version": 2})):
            with self.subTest(change=change), self.assertRaises(AdmissionDenied):
                self.changed(model_binding=replace(self.model, **change))
        with self.assertRaises(AdmissionDenied):
            self.changed(estimate_policy=replace(self.arguments["estimate_policy"], profile_sha256="0" * 64))
        with self.assertRaises(AdmissionDenied):
            self.changed(capacity=CapacityPolicy(1000, 900, 1000, 0))
        with self.assertRaises(AdmissionDenied):
            self.changed(provider_binding=replace(self.binding, trusted_local_development=True))
        with self.assertRaises(AdmissionDenied):
            self.changed(provider_binding=replace(self.binding, config_id="not:a:wire:id"))
        for endpoint, purpose in (("http://localhost", "generation"), (self.binding.endpoint, "probe")):
            document = self.profile.document()
            document["provider_binding"].update(endpoint=endpoint, purpose=purpose)
            document["model_binding"]["endpoint"] = endpoint
            with self.subTest(endpoint=endpoint, purpose=purpose), self.assertRaises(AdmissionDenied):
                self.from_document(document)

    def test_deepseek_thinking_and_streaming_are_frozen(self):
        binding = ProviderBinding("deepseek", 2, "deepseek", "deepseek.chat-completions.v1",
            "https://api.deepseek.com", "deepseek-secret")
        model_profile = self.model_profile | {"provider_id": binding.provider_id,
            "api_profile": binding.api_profile, "config_version": 2}
        profile = self.changed(provider_binding=binding,
            model_binding=ModelBinding(binding.endpoint, binding.credential_ref, model_profile, thinking=True),
            estimate_policy=replace(self.arguments["estimate_policy"],
                profile_sha256=sha256(canonical_bytes(model_profile)).hexdigest()), streaming=True)
        self.assertIs(profile.document()["streaming"], True)
        self.assertIs(profile.document()["model_binding"]["thinking"], True)

    def test_tool_projection_rules_and_duplicate_identities_are_preserved(self):
        from contracts.validation import validate

        for name in ("read_note", "tool-1", "A" * 64):
            validate(MODEL_SCHEMA_URI, {"type": "function", "name": name,
                "parameters": {}, "strict": False}, "OpenAIFunctionProjection")
            self.changed(actor_tools=((name, self.tool),))
        for name in ("", "read.note", "A" * 65, "read note"):
            with self.subTest(name=name), self.assertRaises(AdmissionDenied):
                self.changed(actor_tools=((name, self.tool),))
        for tools in ((("read_note", self.tool), ("read_note", self.tool | {"tool_id": "native.other"})),
                      (("read_note", self.tool), ("other", self.tool)),
                      (("read_note", self.tool), ("other", self.tool | {"version": 99}))):
            with self.subTest(tools=tools), self.assertRaises(AdmissionDenied):
                self.changed(actor_tools=tools)

    def test_selection_requires_explicit_exact_configuration_and_rejects_ambiguity(self):
        registry = TrustedRunProfiles((self.profile,))
        self.assertIs(registry.select(self.selection), self.profile)
        for key in ("configuration_ref", "model_id", "provider_id", "api_profile"):
            selection = self.selection.copy()
            selection[key] = "other"
            with self.subTest(field=key), self.assertRaises(AdmissionDenied):
                registry.select(selection)
        selection = self.selection.copy()
        del selection["configuration_ref"]
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_CONFIGURATION_REQUIRED"):
            registry.select(selection)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_AMBIGUOUS"):
            TrustedRunProfiles((self.profile, self.changed(profile_version=2))).select(self.selection)
        with self.assertRaises(AdmissionDenied):
            TrustedRunProfiles([self.profile])
        for key in ("thinking", "endpoint", "credential", "capacity", "streaming"):
            with self.subTest(override=key), self.assertRaises(AdmissionDenied):
                registry.select(self.selection | {key: "override"})

    def test_check_request_accepts_persisted_subset_and_rejects_inadequate_output_budget(self):
        self.profile.check_request(self.request)
        self.profile.check_request(self.request | {"text": "Explain original requirement"})
        request = deepcopy(self.request)
        request["budget"]["max_output_tokens_per_attempt"] = 999
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_OUTPUT_BUDGET_EXCEEDED"):
            self.profile.check_request(request)
        for key in self.request["budget"]:
            request = deepcopy(self.request)
            request["budget"][key] = float(request["budget"][key])
            with self.subTest(budget=key), self.assertRaises(AdmissionDenied):
                self.profile.check_request(request)
        with self.assertRaisesRegex(AdmissionDenied, "RUN_PROFILE_SELECTION_MISMATCH"):
            self.profile.check_request(self.request | {"execution_mode": "isolated_container"})
        request = deepcopy(self.request)
        request["model"]["model_id"] = "different"
        with self.assertRaises(AdmissionDenied):
            self.profile.check_request(request)

    def test_creation_checks_original_arguments(self):
        arguments = {key: self.arguments[key] for key in
            ("catalog", "graph_version", "state_schema_version", "capabilities")}
        arguments["binding"] = self.binding
        self.profile.check_creation(self.request, **arguments)
        for key, replacement in (("binding", replace(self.binding, config_version=2)),
            ("catalog", self.catalog | {"version": 2}), ("graph_version", "another-v1"),
            ("state_schema_version", True), ("capabilities", frozenset())):
            with self.subTest(field=key), self.assertRaises(AdmissionDenied):
                self.profile.check_creation(self.request, **(arguments | {key: replacement}))
