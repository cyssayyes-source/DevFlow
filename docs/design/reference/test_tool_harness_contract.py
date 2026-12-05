"""Offline checks for unreleased design contracts; no adapters are invoked."""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path
from typing import get_type_hints, is_typeddict

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource
from referencing.exceptions import NoSuchResource, Unresolvable

from . import graph_state, tool_harness


ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = Path(__file__).with_name("tool-harness.schema.json")
ARTIFACT = {"artifact_id": "fixture", "sha256": "a" * 64, "size_bytes": 1, "classification": "restricted_raw"}
TOOL = {"tool_id": "native.inspect_config", "version": 1, "definition_digest": "b" * 64, "definition_ref": ARTIFACT}
SCHEMA_REF = {"schema_id": "urn:devflow:fixture", "sha256": "c" * 64, "document_ref": ARTIFACT}
LIMITS = {"timeout_ms": 1000, "max_argument_bytes": 1024, "max_result_bytes": 1024, "max_artifact_bytes": 4096, "max_items": 10}
DEFINITION = {
    "tool_id": TOOL["tool_id"], "version": 1,
    "origin": {"kind": "native", "handler_key": "inspect_config", "implementation_digest": "d" * 64},
    "description_ref": ARTIFACT, "input_schema": SCHEMA_REF, "output_schema": SCHEMA_REF,
    "required_capabilities": ["filesystem_read"], "effect_profile_ref": ARTIFACT,
    "permission_profile_ref": ARTIFACT, "recovery_class": "read_only", "verifier_profile_ref": None,
    "execution_modes": ["controlled_local"], "cancellation": "cooperative", "limits": LIMITS,
}


class ToolHarnessContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

        def reject(uri):
            raise NoSuchResource(ref=uri)

        registry = Registry(retrieve=reject)
        for path in (
            ROOT / "contracts/schemas/common.schema.json",
            ROOT / "contracts/schemas/tools.schema.json",
            SCHEMA_PATH,
        ):
            document = json.loads(path.read_text(encoding="utf-8"))
            Draft202012Validator.check_schema(document)
            registry = registry.with_resource(document["$id"], Resource.from_contents(document))
        cls.validator = Draft202012Validator(cls.schema, registry=registry, format_checker=FormatChecker())

    def check(self, name, value):
        self.validator.evolve(schema={"$ref": f'{self.schema["$id"]}#/$defs/{name}'}).validate(value)

    def test_native_and_mcp_extensions_do_not_require_a_name_enum(self):
        for name in ("native.inspect_config", "native.thirteenth_tool", "native.fourteenth_tool"):
            value = copy.deepcopy(DEFINITION)
            value["tool_id"] = name
            self.check("ToolDefinition", value)
        value = copy.deepcopy(DEFINITION)
        value["tool_id"] = "mcp.server_a.inspect_config"
        value["origin"] = {"kind": "mcp", "server_id": "server_a", "remote_tool_name": "inspect/config", "server_profile_digest": "e" * 64}
        self.check("ToolDefinition", value)

    def test_registration_rejects_namespace_mismatch_and_missing_verifier(self):
        for patch in (
            {"tool_id": "unscoped_tool"},
            {"tool_id": "mcp.server_a.fake_native"},
            {"recovery_class": "verifiable_write", "verifier_profile_ref": None},
            {"approved": True},
            {"version": 0},
        ):
            with self.subTest(patch=patch):
                with self.assertRaises(ValidationError):
                    self.check("ToolDefinition", {**DEFINITION, **patch})
        self.check("ToolDefinition", {**DEFINITION, "recovery_class": "verifiable_write", "verifier_profile_ref": ARTIFACT})

    def test_non_actor_roles_cannot_expose_execution_tools(self):
        exposure = {
            "catalog": {"catalog_id": "catalog", "version": 1, "catalog_digest": "f" * 64, "manifest_ref": ARTIFACT},
            "role": "actor", "profile_digest": "d" * 64,
            "entries": [{"provider_name": "inspect_config", "tool": TOOL, "provider_schema_ref": ARTIFACT}],
        }
        self.check("ModelToolExposure", exposure)
        for role in ("planner", "evaluator", "reporter", "compactor"):
            with self.subTest(role=role):
                with self.assertRaises(ValidationError):
                    self.check("ModelToolExposure", {**exposure, "role": role})
                self.check("ModelToolExposure", {**exposure, "role": role, "entries": []})

    def test_started_and_unknown_results_cannot_claim_completion(self):
        identity = {"call_id": "call", "tool": TOOL, "evidence_ref": ARTIFACT}
        process = {"resource_id": "resource", "run_id": "run", "workspace_id": "workspace", "execution_epoch": 1, "launch_call_id": "call", "backend_id": "backend", "identity_ref": ARTIFACT}
        started = {**identity, "kind": "process_started", "process": process, "output_cursor_ref": ARTIFACT}
        unknown = {**identity, "kind": "unknown", "reason_code": "RESULT_UNKNOWN"}
        completed = {**identity, "kind": "completed", "outcome": "succeeded", "data_ref": ARTIFACT, "error_code": None, "truncated": False}
        for result in (started, unknown, completed):
            self.check("AdapterResult", result)
        for result in (started, unknown):
            with self.assertRaises(ValidationError):
                self.check("AdapterResult", {**result, "outcome": "succeeded"})
        with self.assertRaises(ValidationError):
            self.check("AdapterResult", {**completed, "outcome": "failed"})
        self.check("AdapterResult", {**completed, "outcome": "failed", "error_code": "EXECUTION_FAILED"})

    def test_hooks_cannot_become_approval_and_only_receive_projections(self):
        self.check("HookDecision", {"kind": "continue"})
        self.check("HookDecision", {"kind": "veto", "reason_code": "HOOK_VETO", "evidence_ref": ARTIFACT})
        with self.assertRaises(ValidationError):
            self.check("HookDecision", {"kind": "continue", "approved": True})
        view = {"run_id": "run", "call_id": "call", "tool": TOOL, "arguments_projection_ref": ARTIFACT, "execution_policy_digest": "d" * 64}
        with self.assertRaises(ValidationError):
            self.check("HookView", view)
        self.check("HookView", {**view, "arguments_projection_ref": {**ARTIFACT, "classification": "redacted_projection"}})

    def test_wire_bounds_and_deadline_are_enforced(self):
        invocation = {
            "run_id": "run", "workspace_id": "workspace", "execution_epoch": 1, "call_id": "call", "tool": TOOL,
            "arguments_ref": ARTIFACT, "arguments_hash": "a" * 64, "execution_policy_digest": "d" * 64,
            "execution_workspace_ref": ARTIFACT, "reservation_ref": ARTIFACT,
            "deadline_at": "2026-12-05T00:00:00Z", "limits": LIMITS,
        }
        self.check("ReservedInvocation", invocation)
        with self.assertRaises(ValidationError):
            self.check("ReservedInvocation", {**invocation, "deadline_at": "tomorrow"})
        for field in LIMITS:
            with self.subTest(field=field):
                with self.assertRaises(ValidationError):
                    self.check("ToolLimits", {**LIMITS, field: 0})
        with self.assertRaises(ValidationError):
            self.check("ToolLimits", {**LIMITS, "max_argument_bytes": 1048577})

    def test_schema_fields_and_required_keys_match_design_types(self):
        shapes = [graph_state.ToolRef, graph_state.ToolCatalogSnapshot]
        shapes.extend(
            value for name, value in vars(tool_harness).items()
            if is_typeddict(value) and value.__module__ == tool_harness.__name__ and name != "ResultIdentity"
        )
        for shape in shapes:
            with self.subTest(type=shape.__name__):
                definition = self.schema["$defs"][shape.__name__]
                self.assertEqual(set(definition["properties"]), set(get_type_hints(shape)))
                self.assertEqual(set(definition["required"]), set(get_type_hints(shape)))
                self.assertIs(definition["additionalProperties"], False)

    def test_unknown_schema_references_are_rejected_offline(self):
        with self.assertRaises(Unresolvable):
            self.validator.evolve(schema={"$ref": "https://unregistered.invalid/schema.json"}).validate({})


if __name__ == "__main__":
    unittest.main()
