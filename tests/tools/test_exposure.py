from copy import deepcopy
import unittest

from contracts.validation import ContractError, loads
from devflow.tools.validation import digest
from test_harness import HarnessFixture


class ProviderExposureTests(unittest.TestCase):
    def setUp(self):
        self.f = HarnessFixture()
        self.profile = "c" * 64
        self.schema = self.f.definition["input_schema"]["document_ref"]
        self.exposure = {"catalog": self.f.catalog, "role": "actor", "profile_digest": self.profile,
                         "entries": [{"provider_name": "echo_1", "tool": self.f.tool, "provider_schema_ref": self.schema}]}

    def verify(self, profile, name, definition, schema):
        # A test profile that exposes the input schema unchanged. Real providers
        # must supply their own lossless conversion verifier from B.
        expected = loads(self.f.artifacts.read(definition["input_schema"]["document_ref"], 65536))
        return profile == self.profile and name == "echo_1" and schema == expected

    def resolve(self, **changes):
        return self.f.registry.provider_exposures(self.exposure, expected_profile_digest=self.profile,
                                                  verify_projection=changes.get("verify", self.verify))

    def test_exact_verified_projection_returns_detached_schema_and_tool(self):
        result = self.resolve()[0]
        self.assertEqual(result.tool, self.f.tool)
        self.assertEqual(result.provider_name, "echo_1")
        result.schema["properties"]["text"]["maxLength"] = 100000
        result.tool["definition_digest"] = "0" * 64
        self.assertEqual(self.resolve()[0].schema["properties"]["text"]["maxLength"], 32)
        self.assertEqual(self.f.registry.definition(self.f.tool), self.f.definition)

    def test_profile_mismatch_precedes_projection_verifier(self):
        called = []
        self.exposure["profile_digest"] = "d" * 64
        with self.assertRaises(ContractError) as raised:
            self.resolve(verify=lambda *args: called.append(args) or True)
        self.assertEqual(raised.exception.code, "TOOL_EXPOSURE_PROFILE_MISMATCH")
        self.assertEqual(called, [])

    def test_missing_and_tampered_artifacts_never_pass_verification(self):
        self.f.artifacts.objects[self.schema["artifact_id"]] = b"{}"
        with self.assertRaises(ContractError):
            self.resolve()

    def test_widened_schema_is_rejected_by_profile_verifier(self):
        schema = loads(self.f.artifacts.read(self.schema, 65536))
        schema["properties"]["text"]["maxLength"] = 1000
        self.exposure["entries"][0]["provider_schema_ref"] = self.f.artifacts.put(schema)
        with self.assertRaises(ContractError) as raised:
            self.resolve()
        self.assertEqual(raised.exception.code, "TOOL_SCHEMA_UNSUPPORTED")

    def test_verifier_cannot_mutate_material_and_must_return_true(self):
        def mutating(profile, name, definition, schema):
            definition["tool_id"] = "bad"
            schema.clear()
            return True
        result = self.resolve(verify=mutating)[0]
        self.assertEqual(result.tool, self.f.tool)
        self.assertEqual(result.schema["type"], "object")
        for value in (False, None, 1, "true"):
            with self.subTest(value=value), self.assertRaises(ContractError):
                self.resolve(verify=lambda *args: value)
        def broken(*args):
            raise RuntimeError("profile conversion failed")
        with self.assertRaises(ContractError):
            self.resolve(verify=broken)

    def test_empty_role_still_verifies_catalog_and_collision_is_rejected(self):
        self.exposure["role"] = "planner"
        self.exposure["entries"] = []
        self.assertEqual(self.resolve(), ())
        self.exposure["catalog"] = {**self.f.catalog, "catalog_digest": "0" * 64}
        with self.assertRaises(ContractError):
            self.resolve()

    def test_all_entries_are_validated_before_any_projection_is_returned(self):
        other = deepcopy(self.f.definition)
        other["tool_id"] = "native.second"
        tool = self.f.ref(other)
        self.f.registry.register(tool)
        manifest = {"catalog_id": "catalog_test", "version": 2, "tools": [self.f.tool, tool]}
        self.exposure["catalog"] = {"catalog_id": "catalog_test", "version": 2,
                                    "catalog_digest": digest(manifest), "manifest_ref": self.f.artifacts.put(manifest)}
        self.exposure["entries"].append({"provider_name": "second", "tool": tool,
                                         "provider_schema_ref": self.f.artifacts.put({"invalid": True})})
        with self.assertRaises(ContractError):
            self.resolve()


if __name__ == "__main__":
    unittest.main()
