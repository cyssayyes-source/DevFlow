from copy import deepcopy
import unittest

from contracts.validation import ContractError, loads
from devflow.infrastructure.models.tool_projection import FixedToolProjection
from devflow.tools.validation import SchemaCatalog, digest
from tests.models.provider_fixtures import PROVIDERS, profile
from tests.tools.test_harness import HarnessFixture


class ToolProjectionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = HarnessFixture()
        self.schemas = SchemaCatalog(self.fixture.artifacts.read)

    def exposure(self, projector, schema):
        return {"catalog": self.fixture.catalog, "role": "actor", "profile_digest": projector.profile_digest,
                "entries": [{"provider_name": "echo_fixed", "tool": self.fixture.tool,
                             "provider_schema_ref": self.fixture.artifacts.put(schema)}]}

    def test_both_profiles_pass_real_registry_verifier_and_retain_constraints(self):
        for provider in PROVIDERS:
            projector = FixedToolProjection(profile(provider), self.schemas)
            definition = deepcopy(self.fixture.definition)
            schema = projector.project("echo_fixed", definition)
            verified = self.fixture.registry.provider_exposures(
                self.exposure(projector, schema), expected_profile_digest=projector.profile_digest,
                verify_projection=projector.verify_projection,
            )
            self.assertEqual(verified[0].tool, self.fixture.tool)
            self.assertEqual(verified[0].schema, schema)
            original = loads(self.fixture.artifacts.read(definition["input_schema"]["document_ref"], 65536))
            original.pop("$id")
            original.pop("$schema")
            actual = schema["parameters"] if provider == "openai" else schema["function"]["parameters"]
            self.assertEqual(actual, original)
            self.assertEqual(definition, self.fixture.definition)

    def test_changed_name_profile_constraint_wrapper_and_boolean_rejected(self):
        projector = FixedToolProjection(profile("openai"), self.schemas)
        original = projector.project("echo_fixed", self.fixture.definition)
        mutations = []
        for field, value in (("name", "other"), ("strict", 0), ("extra", True)):
            mutations.append({**deepcopy(original), field: value})
        bad = deepcopy(original)
        bad["parameters"]["properties"]["text"]["maxLength"] = 33
        mutations.append(bad)
        bad = deepcopy(original)
        bad["parameters"]["additionalProperties"] = True
        mutations.append(bad)
        bad = deepcopy(original)
        bad["parameters"]["required"] = []
        mutations.append(bad)
        mutations.append({"type": "function", "function": {"name": "echo_fixed", "parameters": original["parameters"]}})
        for schema in mutations:
            with self.subTest(schema=schema), self.assertRaises(ContractError):
                self.fixture.registry.provider_exposures(self.exposure(projector, schema),
                    expected_profile_digest=projector.profile_digest, verify_projection=projector.verify_projection)
        self.assertFalse(projector.verify_projection("0" * 64, "echo_fixed", self.fixture.definition, original))

    def test_external_or_local_references_and_tampered_original_rejected(self):
        projector = FixedToolProjection(profile("deepseek"), self.schemas)
        for reference in ("https://example.invalid/schema", "#/$defs/Text"):
            definition = deepcopy(self.fixture.definition)
            schema = {"$id": "urn:devflow:reference", "type": "object", "additionalProperties": False, "$ref": reference}
            artifact = self.fixture.artifacts.put(schema)
            definition["input_schema"] = {"schema_id": schema["$id"], "sha256": artifact["sha256"], "document_ref": artifact}
            with self.assertRaises(ContractError):
                projector.project("echo_fixed", definition)
        ref = self.fixture.definition["input_schema"]["document_ref"]
        self.fixture.artifacts.objects[ref["artifact_id"]] = b"{}"
        with self.assertRaises(ContractError):
            projector.project("echo_fixed", self.fixture.definition)

    def test_profile_snapshot_and_returned_projection_are_not_mutable_aliases(self):
        model_profile = profile("deepseek")
        projector = FixedToolProjection(model_profile, self.schemas)
        expected_digest = digest(model_profile)
        model_profile["api_profile"] = "openai.responses.v1"
        first = projector.project("echo_fixed", self.fixture.definition)
        first["function"]["parameters"]["required"] = []
        second = projector.project("echo_fixed", self.fixture.definition)
        self.assertEqual(second["function"]["parameters"]["required"], ["text"])
        self.assertEqual(projector.profile_digest, expected_digest)
