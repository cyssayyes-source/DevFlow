from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import unittest

from contracts.validation import ContractError, SCHEMA_ROOT, read_json, validate
from devflow.infrastructure.models.documents import validate_model_document as validate_frozen
from devflow.infrastructure.models.documents_v2 import (
    MODEL_SCHEMA_URI, decode_model_document, encode_model_document,
    validate_attempt_request, validate_attempt_result, validate_model_document,
    validate_model_input, validate_model_output,
)


FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "model-v2"


def legacy(value):
    if type(value) is list:
        return [legacy(item) for item in value]
    if type(value) is not dict:
        return value
    result = {key: legacy(item) for key, item in value.items() if key != "contract_version"}
    if "tool_catalog" in result:
        for key in ("role", "tool_catalog", "tool_exposure_ref", "tool_exposure_digest"):
            del result[key]
        if "expected_step_version" in result:
            result["tools"] = [{"name": "read_file", "version": 1}]
    if "source_run_id" in result:
        result["schema_version"] = 1
    if "provider_name" in result:
        del result["provider_name"]
        result["invocation"] = {"name": "read_file", "version": 1, "arguments": {"path": "README.md", "start_line": 1, "max_lines": 20}}
    return result


class NativeModelDocumentTests(unittest.TestCase):
    def setUp(self):
        self.documents = read_json(FIXTURES / "valid.json")
        self.request = self.documents["ModelAttemptRequest"]

    def test_every_domain_fixture_round_trips_and_matches_authoritative_schema(self):
        schema = read_json(SCHEMA_ROOT / "model-v2" / "model.schema.json")
        self.assertEqual(schema["$id"], MODEL_SCHEMA_URI)
        for kind, value in self.documents.items():
            with self.subTest(kind=kind):
                validate(MODEL_SCHEMA_URI, value, kind)
                encoded = encode_model_document(kind, value)
                self.assertEqual(decode_model_document(kind, encoded), value)
                self.assertEqual(encode_model_document(kind, decode_model_document(kind, encoded)), encoded)
        validate_attempt_request(self.request)
        validate_model_input(self.documents["ModelInputBundle"], request=self.request["step"])
        validate_model_document("ModelInputBundle", self.documents["ModelInputBundle"], request=self.request)
        for kind in ("ModelOutput", "ModelAttemptResult", "ContinuationRef"):
            validate_model_document(kind, self.documents[kind], request=self.request)

    def test_structural_and_semantic_rejections_are_reproducible_fixtures(self):
        for case in read_json(FIXTURES / "invalid.json"):
            with self.subTest(case=case["name"]), self.assertRaises(ContractError):
                validate_model_document(case["kind"], case["value"])

    def test_frozen_and_native_protocols_reject_both_directions_of_mixing(self):
        for kind, value in self.documents.items():
            if kind == "ModelProfile":
                continue
            with self.subTest(kind=kind):
                old = legacy(value)
                validate_frozen(kind, old)
                with self.assertRaises(ContractError):
                    validate_model_document(kind, old)
                with self.assertRaises(ContractError):
                    validate_frozen(kind, value)
        for path in (("contract_version",), ("step", "contract_version")):
            mixed = deepcopy(self.request)
            target = mixed
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = "model.v1"
            with self.assertRaises(ContractError):
                validate_attempt_request(mixed)

    def test_request_scope_and_input_hash_are_fixed(self):
        invalid = deepcopy(self.request)
        invalid["execution_epoch"] = 2
        with self.assertRaises(ContractError):
            validate_attempt_request(invalid)
        invalid = deepcopy(self.request)
        invalid["step"]["input_hash"] = "f" * 64
        with self.assertRaises(ContractError):
            validate_attempt_request(invalid)
        for field, changed in (("role", "planner"), ("model_profile", {**self.request["step"]["model_profile"], "model_id": "other-model"}), ("tool_catalog", {**self.request["step"]["tool_catalog"], "catalog_id": "other-catalog"})):
            invalid = deepcopy(self.request)
            invalid["step"][field] = changed
            for kind in ("ModelInputBundle", "ModelOutput", "ModelAttemptResult", "ContinuationRef"):
                with self.subTest(field=field, kind=kind), self.assertRaises(ContractError):
                    validate_model_document(kind, self.documents[kind], request=invalid)
        invalid = deepcopy(self.request)
        invalid["step"]["tool_exposure_ref"]["artifact_id"] = "different-exposure"
        for kind in ("ModelInputBundle", "ModelOutput", "ModelAttemptResult", "ContinuationRef"):
            with self.assertRaises(ContractError):
                validate_model_document(kind, self.documents[kind], request=invalid)

    def test_output_provenance_and_original_attempt_are_bound(self):
        for key, changed in (("attempt_id", "different-attempt"), ("model_step_id", "different-step")):
            output = deepcopy(self.documents["ModelOutput"])
            output[key] = changed
            with self.assertRaises(ContractError):
                validate_model_output(output, request=self.request)
        for key, changed in (("based_input_seq", 1), ("context_revision", 1), ("usage_class", "superseded")):
            output = deepcopy(self.documents["ModelOutput"])
            output["message"]["provenance"][key] = changed
            if key == "usage_class":
                output["message"]["provenance"]["superseded_reason"] = "new-input"
            with self.assertRaises(ContractError):
                validate_model_output(output)
        for field in ("attempt_id", "attempt_no", "execution_epoch"):
            result = deepcopy(self.documents["ModelAttemptResult"])
            result[field] = "other-attempt" if field == "attempt_id" else 2
            with self.assertRaises(ContractError):
                validate_attempt_result(result, request=self.request)

    def test_text_output_also_requires_original_scope_continuation(self):
        output = deepcopy(self.documents["ModelOutput"])
        output["finish_reason"] = "stop"
        output["message"]["message"].update(content="Final text", tool_calls=[])
        validate_model_output(output, request=self.request)
        for field, changed in (("source_run_id", "other-run"), ("source_model_step_id", "other-step"), ("source_attempt_id", "other-attempt"), ("role", "planner")):
            invalid = deepcopy(output)
            invalid["message"]["continuation_ref"][field] = changed
            with self.assertRaises(ContractError):
                validate_model_output(invalid)
        invalid = deepcopy(output)
        invalid["message"]["continuation_ref"] = None
        with self.assertRaises(ContractError):
            validate_model_output(invalid)

    def test_history_preserves_original_role_and_exposure_with_same_catalog(self):
        bundle = deepcopy(self.documents["ModelInputBundle"])
        bundle["role"] = "evaluator"
        self.assertNotEqual(bundle["tool_exposure_ref"], bundle["messages"][1]["continuation_ref"]["tool_exposure_ref"])
        validate_model_input(bundle)
        invalid = deepcopy(bundle)
        invalid["messages"][1]["continuation_ref"]["role"] = "evaluator"
        with self.assertRaises(ContractError):
            validate_model_input(invalid)
        for field, changed in (("source_run_id", "other-run"), ("source_attempt_id", "other-attempt"), ("model_profile", {**bundle["model_profile"], "model_id": "other-model"})):
            invalid = deepcopy(bundle)
            invalid["messages"][1]["continuation_ref"][field] = changed
            with self.assertRaises(ContractError):
                validate_model_input(invalid)
        invalid = deepcopy(bundle)
        invalid["messages"][1]["continuation_ref"]["tool_exposure_digest"] = "f" * 64
        with self.assertRaises(ContractError):
            validate_model_input(invalid)

    def test_tool_groups_are_closed_contiguous_and_in_original_call_order(self):
        bundle = deepcopy(self.documents["ModelInputBundle"])
        second_call = deepcopy(bundle["messages"][1]["message"]["tool_calls"][0])
        second_call["provider_call_id"] = "provider_call_2"
        bundle["messages"][1]["message"]["tool_calls"].append(second_call)
        second_result = deepcopy(bundle["messages"][2])
        second_result["message"]["tool_call_id"] = "provider_call_2"
        bundle["messages"].insert(3, second_result)
        validate_model_input(bundle)
        swapped = deepcopy(bundle)
        swapped["messages"][2], swapped["messages"][3] = swapped["messages"][3], swapped["messages"][2]
        with self.assertRaises(ContractError):
            validate_model_input(swapped)
        interrupted = deepcopy(bundle)
        interrupted["messages"].insert(3, deepcopy(bundle["messages"][-1]))
        with self.assertRaises(ContractError):
            validate_model_input(interrupted)
        duplicate = deepcopy(bundle)
        duplicate["messages"][1]["message"]["tool_calls"][1]["provider_call_id"] = "provider_call_1"
        with self.assertRaises(ContractError):
            validate_model_input(duplicate)
        repeated = deepcopy(bundle)
        repeated["messages"].extend(deepcopy(bundle["messages"][1:4]))
        with self.assertRaises(ContractError):
            validate_model_input(repeated)

    def test_no_provider_name_can_resolve_to_two_definitions_in_one_group(self):
        output = deepcopy(self.documents["ModelOutput"])
        call = deepcopy(output["message"]["message"]["tool_calls"][0])
        call["provider_call_id"] = "other-call"
        call["invocation"]["tool"]["version"] = 3
        output["message"]["message"]["tool_calls"].append(call)
        with self.assertRaises(ContractError):
            validate_model_output(output)

    def test_only_entry_roles_can_call_tools_and_not_executed_requires_reason(self):
        for role in ("planner", "evaluator", "reporter", "compactor"):
            output = deepcopy(self.documents["ModelOutput"])
            output["role"] = role
            output["message"]["continuation_ref"]["role"] = role
            if role == "planner":
                validate_model_output(output)
            else:
                with self.assertRaises(ContractError):
                    validate_model_output(output)
            output["finish_reason"] = "stop"
            output["message"]["message"].update(content="Text candidate", tool_calls=[])
            validate_model_output(output)
        bundle = deepcopy(self.documents["ModelInputBundle"])
        bundle["messages"][2]["message"].update(tool_outcome="not_executed", content="Policy denied")
        validate_model_input(bundle)
        bundle["messages"][2]["message"]["content"] = "  "
        with self.assertRaises(ContractError):
            validate_model_input(bundle)

    def test_fractional_arguments_are_allowed_but_protocol_integer_floats_are_not(self):
        output = self.documents["ModelOutput"]
        self.assertEqual(output["message"]["message"]["tool_calls"][0]["invocation"]["arguments"]["ratio"], 0.5)
        validate_model_output(output)
        paths = {
            "ModelAttemptRequest": [("attempt_no",), ("step", "tool_catalog", "version"), ("step", "input_ref", "size_bytes")],
            "ModelInputBundle": [("schema_version",), ("context", "execution_epoch"), ("messages", 1, "provenance", "based_input_seq")],
            "ModelOutput": [("message", "message", "tool_calls", 0, "invocation", "tool", "version"), ("message", "continuation_ref", "schema_version")],
            "ModelAttemptResult": [("usage", "input_tokens")],
        }
        for kind, variations in paths.items():
            for path in variations:
                value = deepcopy(self.documents[kind])
                target = value
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = float(target[path[-1]])
                validate(MODEL_SCHEMA_URI, value, kind)
                with self.subTest(kind=kind, path=path), self.assertRaises(ContractError):
                    validate_model_document(kind, value)

    def test_partial_cancelled_and_unknown_results_preserve_uncertainty(self):
        for status, finish in (("failed", "error"), ("cancelled", "cancelled"), ("unknown", "unknown")):
            result = deepcopy(self.documents["ModelAttemptResult"])
            result.update(status=status, finish_reason=finish, response_complete=False, response_ref=None,
                          continuation_ref=None, error_code="MODEL_UNAVAILABLE", usage={"input_tokens": None, "output_tokens": None, "cached_input_tokens": None, "measurement_quality": "unknown"})
            validate_attempt_result(result, request=self.request)
        for change in (
            {"response_complete": False}, {"error_code": "MODEL_ERROR"}, {"finish_reason": "length"},
            {"status": "cancelled", "error_code": "CANCELLED"}, {"response_ref": None},
        ):
            result = {**deepcopy(self.documents["ModelAttemptResult"]), **change}
            with self.assertRaises(ContractError):
                validate_attempt_result(result)
        result = deepcopy(self.documents["ModelAttemptResult"])
        result["usage"]["cached_input_tokens"] = result["usage"]["input_tokens"] + 1
        with self.assertRaises(ContractError):
            validate_attempt_result(result)

    def test_strict_json_bounds_and_redacted_errors(self):
        for raw in (b'{"contract_version":"model.v2","contract_version":"model.v2"}', b'{"value":NaN}', b'"\\ud800"', b'\xff', b'', b' ' * 1_048_577, b'[' * 70 + b'0' + b']' * 70):
            with self.assertRaises(ContractError):
                decode_model_document("ModelOutput", raw)
        invalid = deepcopy(self.documents["ModelOutput"])
        invalid["secret-field"] = "must-not-echo-secret"
        with self.assertRaises(ContractError) as raised:
            validate_model_output(invalid)
        self.assertNotIn("must-not-echo-secret", str(raised.exception))
        with self.assertRaises(ContractError):
            encode_model_document("UnknownDocument", {})


if __name__ == "__main__":
    unittest.main()
