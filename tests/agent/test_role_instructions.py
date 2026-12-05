"""The model-visible schema preserves the frozen parser's validation surface."""

from copy import deepcopy
from dataclasses import FrozenInstanceError
from hashlib import sha256
from pathlib import Path
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from contracts.validation import loads, read_json, registry, validator
from devflow.agent.role_instructions import RoleInstructionError, role_instruction
from devflow.agent.role_output import role_output_schema


class RoleInstructionTests(unittest.TestCase):
    def setUp(self):
        self.cases = read_json(Path(__file__).with_name("fixtures") / "role-output-v1" / "outputs.json")

    def test_role_specific_schema_matches_all_fixtures_and_rejections(self):
        for role in ("planner", "actor", "evaluator", "reporter"):
            instruction = role_instruction(role)
            projected = Draft202012Validator(loads(instruction.schema_bytes))
            original = validator(role_output_schema(role))
            for case in self.cases:
                payload = case["payload"]
                variants = [payload, {**payload, "approved": True}, {**payload, "kind": "unknown"}]
                variants.extend({key: value for key, value in payload.items() if key != missing} for missing in payload)
                for value in variants:
                    with self.subTest(role=role, kind=payload["kind"], value=value):
                        self.assertEqual(projected.is_valid(value), original.is_valid(value))
            self.assertNotIn(b'"$ref"', instruction.schema_bytes)
            self.assertNotIn(b'"provider_calls"', instruction.schema_bytes)
            self.assertLess(len(instruction.content), 65_536)

    def test_nested_question_and_plan_constraints_are_retained(self):
        payload = deepcopy(self.cases[1]["payload"])
        payload["response_schema"]["properties"]["choice"]["enum"] = ["Repeated", "Repeated"]
        plan = deepcopy(self.cases[0]["payload"])
        plan["steps"][0]["acceptance"][0]["kind"] = "made_up_evidence"
        for value in (payload, plan):
            self.assertFalse(validator(role_output_schema("planner")).is_valid(value))
            self.assertFalse(Draft202012Validator(loads(role_instruction("planner").schema_bytes)).is_valid(value))

    def test_deterministic_immutable_instruction_and_registry(self):
        before = deepcopy(registry().contents(role_output_schema("planner").split("#")[0]))
        first, second = role_instruction("planner"), role_instruction("planner")
        self.assertEqual(first, second)
        self.assertEqual(first.sha256, sha256(first.content).hexdigest())
        self.assertEqual(first.expected_schema, role_output_schema("planner"))
        with self.assertRaises(FrozenInstanceError):
            first.content = b"changed"
        self.assertEqual(registry().contents(role_output_schema("planner").split("#")[0]), before)
        self.assertEqual(len({role_instruction(role).sha256 for role in ("planner", "actor", "evaluator", "reporter")}), 4)

    def test_unknown_role_and_compactor_stay_closed(self):
        for role in ("compactor", "system", "Actor", "", None, [], 1):
            with self.subTest(role=role), self.assertRaises(RoleInstructionError):
                role_instruction(role)

    def test_unresolved_cyclic_or_new_scope_schema_fails_closed(self):
        reference = role_output_schema("reporter")
        base = reference.split("#")[0]
        for body in ({"$ref": "https://untrusted.invalid/schema"},
                     {"$ref": "#/$defs/ReporterOutput"}, {"$id": "nested", "type": "object"},
                     {"$dynamicRef": "#anchor"}):
            resource = Resource.from_contents({"$id": base, "$defs": {"ReporterOutput": body}}, default_specification=DRAFT202012)
            schemas = Registry().with_resource(base, resource)
            with self.subTest(body=body), patch("devflow.agent.role_instructions.registry", return_value=schemas):
                with self.assertRaises(RoleInstructionError):
                    role_instruction("reporter")


if __name__ == "__main__":
    unittest.main()
