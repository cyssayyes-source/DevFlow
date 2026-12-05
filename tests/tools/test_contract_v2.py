from copy import deepcopy
import hashlib
import json
import socket
import unittest
from unittest.mock import patch

from contracts.tools_v2 import (
    tool_fact_from_json, tool_fact_to_json, validate_definition_binding,
    validate_tool_fact, validate_tool_result_binding,
)
from contracts.validation import ContractError, SCHEMA_ROOT, read_json
from devflow.tools.validation import validate_harness
from tests.tools.test_harness import HarnessFixture


class ToolContractTests(unittest.TestCase):
    def setUp(self):
        self.f = HarnessFixture()

    def test_formal_resource_replaces_candidate_without_duplicate_definitions(self):
        schema = read_json(SCHEMA_ROOT / "tools-v2" / "tools.schema.json")
        self.assertEqual(schema["$id"], "https://schemas.devflow.invalid/tools/v2/tools.schema.json")
        candidate = SCHEMA_ROOT.parent.parent / "backend/src/devflow/tools/harness.schema.json"
        self.assertFalse(candidate.exists())
        for kind, value in (("ToolDefinition", self.f.definition), ("ToolRef", self.f.tool),
                            ("ToolCatalogSnapshot", self.f.catalog), ("ReservedInvocation", self.f.invocation)):
            with self.subTest(kind=kind):
                validate_harness(kind, value)
                self.assertEqual(tool_fact_from_json(kind, tool_fact_to_json(kind, value)), value)

    def test_positive_and_negative_fixtures_validate_without_network(self):
        directory = SCHEMA_ROOT.parent / "fixtures" / "tools-v2"
        with patch.object(socket, "create_connection", side_effect=AssertionError("network forbidden")):
            for case in read_json(directory / "valid.json")["tools"]:
                validate_tool_fact(case["kind"], case["value"])
            for case in read_json(directory / "invalid.json")["tools"]:
                with self.subTest(case=case), self.assertRaises(ContractError):
                    validate_tool_fact(case["kind"], case["value"])

    def test_definition_digest_is_canonical_and_artifact_digest_is_raw(self):
        reference = deepcopy(self.f.tool)
        raw = json.dumps(self.f.definition, indent=2).encode()
        reference["definition_ref"]["sha256"] = hashlib.sha256(raw).hexdigest()
        reference["definition_ref"]["size_bytes"] = len(raw)
        validate_definition_binding(reference, self.f.definition)
        reference["definition_digest"] = "0" * 64
        with self.assertRaises(ContractError):
            validate_definition_binding(reference, self.f.definition)

    def test_schema_artifact_digest_must_match_exact_document(self):
        ref = deepcopy(self.f.definition["input_schema"])
        ref["sha256"] = "0" * 64
        with self.assertRaises(ContractError):
            validate_tool_fact("SchemaRef", ref)

    def test_result_call_and_exact_tool_must_match_invocation(self):
        result = {"kind": "completed", "call_id": self.f.invocation["call_id"], "tool": self.f.tool,
                  "evidence_ref": self.f.evidence, "outcome": "succeeded", "data_ref": self.f.evidence,
                  "error_code": None, "truncated": False}
        validate_tool_result_binding(result, self.f.invocation)
        for changed in ({**result, "call_id": "wrong"}, {**result, "tool": {**self.f.tool, "version": 2}}):
            with self.assertRaises(ContractError):
                validate_tool_result_binding(changed, self.f.invocation)

    def test_background_declaration_is_not_a_capability_grant(self):
        invocation = self.f.invocation
        process = {"resource_id": "resource_1", "run_id": invocation["run_id"], "workspace_id": invocation["workspace_id"],
                   "execution_epoch": invocation["execution_epoch"], "launch_call_id": invocation["call_id"],
                   "backend_id": "windows_job", "identity_ref": self.f.evidence}
        result = {"kind": "process_started", "call_id": invocation["call_id"], "tool": self.f.tool,
                  "evidence_ref": self.f.evidence, "process": process, "output_cursor_ref": self.f.evidence}
        validate_tool_fact("AdapterResult", result)
        with self.assertRaises(ContractError):
            validate_tool_result_binding(result, invocation)
        validate_tool_result_binding(result, invocation, allow_background=True)
        process["execution_epoch"] += 1
        with self.assertRaises(ContractError):
            validate_tool_result_binding(result, invocation, allow_background=True)

    def test_catalog_and_exposure_collision_are_rejected(self):
        manifest = {"catalog_id": "catalog_1", "version": 1,
                    "tools": [self.f.tool, {**self.f.tool, "definition_digest": "0" * 64}]}
        with self.assertRaises(ContractError):
            validate_tool_fact("ToolCatalogManifest", manifest)
        entry = {"provider_name": "echo", "tool": self.f.tool, "provider_schema_ref": self.f.evidence}
        exposure = {"catalog": self.f.catalog, "role": "actor", "profile_digest": "0" * 64,
                    "entries": [entry, {**entry, "provider_name": "alias"}]}
        with self.assertRaises(ContractError):
            validate_tool_fact("ModelToolExposure", exposure)

    def test_old_wire_version_and_unknown_fact_are_rejected(self):
        old = {"call_id": "call_1", "tool_version": 1, "outcome": "succeeded", "summary": "ok",
               "data": {"entries": [], "next_cursor": None}, "artifact_refs": [], "error_code": None,
               "evidence": [], "truncated": False}
        with self.assertRaises(ContractError):
            validate_tool_fact("AdapterResult", old)
        with self.assertRaises(ContractError):
            validate_tool_fact("NotRegistered", {})


if __name__ == "__main__":
    unittest.main()
