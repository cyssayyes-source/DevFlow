"""The fixed desktop policy freezes installed references without granting work."""

from dataclasses import replace
from hashlib import sha256
import unittest
from unittest.mock import patch

from contracts.validation import ContractError
from devflow.agent.agent_documents import decode_agent_document
from devflow.agent.decisions import AcceptanceCriterion, LoopPolicy, PlanRequirements
from devflow.runtime.desktop_profile_preset import LEGACY_POLICY_ID, POLICY_ID, build_desktop_read_profile
from devflow.runtime.execution_owner import GRAPH_VERSION, STATE_SCHEMA_VERSION
from devflow.runtime.native_catalog import NativeReadCatalog
from devflow.application.common.errors import AdmissionDenied
from devflow.application.common.credentials import ProviderBinding, SecretValue
from devflow.agent.state.controlled_run import CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION
from devflow.application.runs.profiles import FrozenRunProfile
from devflow.tools.validation import canonical_bytes
from tests.runtime.support import NOW, RuntimeFixture


class DesktopProfilePresetTests(RuntimeFixture, unittest.TestCase):
    def setUp(self):
        self.setup_runtime()
        self.catalog = NativeReadCatalog(self.db, self.store).install(created_at=NOW)
        self.choice = {"model_id": "model_one", "thinking": False, "streaming": False}

    def build(self, *, binding=None, choice=None, catalog=None):
        return build_desktop_read_profile(self.binding if binding is None else binding,
            **(self.choice if choice is None else choice), catalog=self.catalog if catalog is None else catalog)

    def test_fixed_policy_and_original_catalog_references_are_exact(self):
        profile = self.build()
        document = profile.document()
        self.assertEqual(profile, self.build())
        self.assertEqual(FrozenRunProfile(profile.content), profile)
        self.assertEqual(document["profile_id"], "desktop_" + sha256(self.binding.config_id.encode()).hexdigest())
        self.assertEqual(document["profile_version"], self.binding.config_version)
        self.assertEqual((document["graph_version"], document["state_schema_version"]),
                         (CONTROLLED_RUN_GRAPH_VERSION, CONTROLLED_RUN_STATE_VERSION))
        self.assertEqual(document["tool_catalog"], self.catalog.snapshot)
        self.assertEqual(document["actor_tools"], [{"provider_name": operation, "tool": self.catalog.tools[operation]}
            for operation in ("list_files", "read_file", "search_text")])
        self.assertEqual(document["capabilities"], ["workspace_read"])
        self.assertEqual((document["max_tool_calls"], document["max_output_tokens"], document["timeout_seconds"]),
                         (4, 4096, 60))
        self.assertEqual(document["capacity"], {"context_tokens": 32768, "input_limit_tokens": 24576,
            "max_output_tokens": 4096, "margin_tokens": 1024, "max_request_bytes": 1048576, "max_messages": 256})
        model_profile = document["model_binding"]["profile"]
        self.assertEqual(model_profile["adapter_version"], "langchain_models_v1")
        self.assertEqual(model_profile["capability_version"], POLICY_ID)
        self.assertEqual(document["estimate_policy"], {"profile_sha256": sha256(canonical_bytes(model_profile)).hexdigest(),
            "version": "desktop-byte-estimate-v1", "tokens_per_byte": 1, "request_overhead_tokens": 1024,
            "message_overhead_tokens": 32, "tool_overhead_tokens": 64})
        self.assertEqual(decode_agent_document(canonical_bytes(document["requirements"]), expected_type=PlanRequirements),
            PlanRequirements(frozenset({"original_request"}),
                (AcceptanceCriterion("request_addressed", "semantic", "original_request"),),
                frozenset(), frozenset({"workspace_read"}), 8))
        self.assertEqual(decode_agent_document(canonical_bytes(document["loop_policy"]), expected_type=LoopPolicy),
            LoopPolicy(POLICY_ID, 1, 128, 8, 3, 4, 3, 3, 3))

    def test_provider_thinking_and_streaming_are_explicit(self):
        deepseek = ProviderBinding("deepseek", 2, "deepseek", "deepseek.chat-completions.v1",
            "https://api.deepseek.com", "deepseek_ref")
        for binding in (self.binding, deepseek):
            for thinking in (False, True):
                for streaming in (False, True):
                    with self.subTest(provider=binding.provider_id, thinking=thinking, streaming=streaming):
                        choice = {"model_id": "model_one", "thinking": thinking, "streaming": streaming}
                        if binding.provider_id == "openai" and thinking:
                            with self.assertRaisesRegex(AdmissionDenied, "DESKTOP_MODEL_THINKING_UNSUPPORTED"):
                                self.build(binding=binding, choice=choice)
                        else:
                            document = self.build(binding=binding, choice=choice).document()
                            self.assertIs(document["streaming"], streaming)
                            self.assertIs(document["model_binding"]["thinking"], thinking)
                            self.assertEqual(document["model_binding"]["profile"]["provider_id"], binding.provider_id)
                            self.assertEqual(document["model_binding"]["profile"]["config_version"], binding.config_version)

    def test_legacy_policy_remains_exact_and_unknown_policies_are_refused(self):
        legacy = build_desktop_read_profile(self.binding, **self.choice,
            catalog=self.catalog, policy_id=LEGACY_POLICY_ID)
        document = legacy.document()
        self.assertEqual((document["graph_version"], document["state_schema_version"]),
                         (GRAPH_VERSION, STATE_SCHEMA_VERSION))
        self.assertEqual(document["model_binding"]["profile"]["capability_version"], LEGACY_POLICY_ID)
        self.assertEqual(document["loop_policy"]["value"]["policy_id"], LEGACY_POLICY_ID)
        self.assertNotEqual(legacy.sha256, self.build().sha256)
        for policy_id in ("", "desktop-readonly-v3", True, None):
            with self.subTest(policy_id=policy_id), self.assertRaisesRegex(AdmissionDenied, "DESKTOP_PROFILE_PRESET_CHANGED"):
                build_desktop_read_profile(self.binding, **self.choice, catalog=self.catalog, policy_id=policy_id)

    def test_choice_requires_exact_scalar_types(self):
        for fields in (("", False, False), ("x" * 257, False, False), (True, False, False),
                       (1, False, False), ("model", 0, False), ("model", "disabled", False),
                       ("model", False, 0), ("model", False, 1), ("model", False, "false")):
            with self.subTest(fields=fields), self.assertRaises((AdmissionDenied, ContractError)):
                self.build(choice=dict(zip(("model_id", "thinking", "streaming"), fields)))
        for binding, catalog in ((None, self.catalog), (self.binding, {})):
            with self.assertRaises(AdmissionDenied):
                build_desktop_read_profile(binding, **self.choice, catalog=catalog)
        with self.assertRaises(AdmissionDenied):
            self.build(binding=replace(self.binding, trusted_local_development=True))

    def test_supplied_catalog_cannot_substitute_or_duplicate_native_operations(self):
        cases = [replace(self.catalog, bindings=self.catalog.bindings[:2]),
                 replace(self.catalog, bindings=(self.catalog.bindings[0],) * 3),
                 replace(self.catalog, bindings=list(self.catalog.bindings)),
                 replace(self.catalog, _snapshot=b"{}")]
        wrong_tool = dict(self.catalog.tools["read_file"], tool_id="native.execute_process")
        changed = replace(self.catalog.bindings[1], tool=canonical_bytes(wrong_tool))
        cases.append(replace(self.catalog, bindings=(self.catalog.bindings[0], changed, self.catalog.bindings[2])))
        for catalog in cases:
            with self.subTest(bindings=len(catalog.bindings)), self.assertRaises((AdmissionDenied, ContractError)):
                self.build(catalog=catalog)
        reversed_catalog = replace(self.catalog, bindings=tuple(reversed(self.catalog.bindings)))
        self.assertEqual(self.build(catalog=reversed_catalog), self.build())

    def test_construction_has_no_database_artifact_credential_or_transport_effects(self):
        original = self.build()
        with self.db.snapshot() as reader:
            before = tuple(reader.iterdump())
        files = {path.relative_to(self.root): path.read_bytes() for path in (self.root / "artifacts").rglob("*") if path.is_file()}
        with patch.object(self.db, "transaction", side_effect=AssertionError("database write")), \
                patch.object(self.db, "snapshot", side_effect=AssertionError("database read")), \
                patch.object(NativeReadCatalog, "install", side_effect=AssertionError("catalog install")), \
                patch.object(self.store, "publish_catalog_raw", side_effect=AssertionError("artifact publication")), \
                patch.object(SecretValue, "reveal", side_effect=AssertionError("credential read")), \
                patch("httpx.AsyncClient", side_effect=AssertionError("HTTP client")):
            profile = self.build()
        self.assertEqual(profile, original)
        document = profile.document()
        document["actor_tools"][0]["tool"]["version"] = 999
        document["model_binding"]["profile"]["model_id"] = "other"
        document["capacity"]["context_tokens"] = 1
        copied_catalog = self.catalog.snapshot
        copied_catalog["version"] = 999
        self.assertEqual(profile, self.build())
        with self.db.snapshot() as reader:
            self.assertEqual(tuple(reader.iterdump()), before)
        self.assertEqual({path.relative_to(self.root): path.read_bytes() for path in (self.root / "artifacts").rglob("*") if path.is_file()}, files)

    def test_config_identity_and_version_remain_distinct_from_content_digest(self):
        original = self.build()
        version = self.build(binding=replace(self.binding, config_version=2)).document()
        other = self.build(binding=replace(self.binding, config_id="another")).document()
        self.assertEqual(version["profile_id"], original.document()["profile_id"])
        self.assertEqual(version["profile_version"], 2)
        self.assertNotEqual(other["profile_id"], original.document()["profile_id"])
        changed = self.build(choice=self.choice | {"model_id": "model_two"})
        self.assertEqual(changed.document()["profile_id"], original.document()["profile_id"])
        self.assertEqual(changed.document()["profile_version"], original.document()["profile_version"])
        self.assertNotEqual(changed.sha256, original.sha256)


if __name__ == "__main__":
    unittest.main()
