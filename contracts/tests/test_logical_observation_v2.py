"""Catalog identity, native input aliases and original observation facts."""

from copy import deepcopy
import unittest

from contracts import logical_observation_v1 as legacy
from contracts import logical_observation_v2 as codec
from contracts.api import validate_http_response
from contracts.tests.test_api import approval_example
from contracts.tests.test_api_v2 import examples_v2
from contracts.tests.test_logical_observation_v1 import snapshot as original_snapshot
from contracts.validation import ContractError


def snapshot(name="native.write_file", version=3, review_name="write_file", review_version=3):
    value = original_snapshot()
    approval = approval_example()
    approval["run_id"] = value["run"]["id"]
    approval["review"].update(tool_name=review_name, tool_version=review_version)
    value.update(contract_version=codec.CONTRACT_VERSION, question=None, approval=approval)
    value["run"].update(status="waiting_approval", blocking_question_id=None, blocking_approval_id=approval["id"])
    value["tools"] = [{"call_id": approval["call_id"], "tool_name": name, "tool_version": version,
                       "status": "planned", "based_input_seq": 0, "context_revision": 0}]
    return value


def approval_response():
    value = examples_v2()["decideApproval"]["response"]
    value["approval"]["review"].update(tool_name="write_file", tool_version=3)
    return value


class LogicalObservationV2Tests(unittest.TestCase):
    def test_exact_catalog_names_versions_and_only_explicit_native_aliases(self):
        cases = [snapshot(), snapshot("native.edit_file", 3, "edit_file", 3),
                 snapshot("mcp.local.write", 7, "mcp.local.write", 7),
                 snapshot("native.apply_patch", 5, "apply_patch", 1),
                 snapshot("native.execute_process", 4, "execute_process", 1)]
        for value in cases:
            with self.subTest(tool=value["tools"]):
                self.assertEqual(codec.decode_snapshot(codec.encode_snapshot(value)), value)
                with self.assertRaises(ContractError):
                    legacy.encode_snapshot(value)
        legacy.encode_snapshot(original_snapshot())
        for value in (snapshot(review_version=1), snapshot(review_name="edit_file"),
                      snapshot("mcp.local.write", 7, "write", 7), snapshot("native.apply_patch", 5, "apply_patch", 2)):
            with self.subTest(tool=value["tools"]), self.assertRaises(ContractError):
                codec.encode_snapshot(value)

    def test_closed_shape_integer_bounds_and_context_provenance_remain_strict(self):
        mutations = []
        for key, item in (("tool_version", 0), ("tool_version", True), ("tool_version", 3.0),
                          ("tool_name", "../escape"), ("tool_name", "x" * 257), ("extra", True)):
            value = snapshot()
            value["approval"]["review"][key] = item
            mutations.append(value)
        for mutate in (lambda value: value["tools"][0].update(tool_version=3.0),
                       lambda value: value["tools"][0].update(context_revision=99),
                       lambda value: value["approval"].update(run_id="foreign"),
                       lambda value: value["approval"].update(based_input_seq=99),
                       lambda value: value["accounting"].update(run_id="foreign"),
                       lambda value: value["tools"].append(deepcopy(value["tools"][0]))):
            value = snapshot()
            mutate(value)
            mutations.append(value)
        value = snapshot()
        value["run"]["context_revision"] = 1
        value["approval"]["context_revision"] = 1
        mutations.append(value)
        for value in mutations:
            with self.subTest(value=value), self.assertRaises(ContractError):
                codec.encode_snapshot(value)
        for content in (b"", b"[]", b"NaN", b"\xff", b" " * (codec.MAX_SNAPSHOT_BYTES + 1),
                        codec.encode_snapshot(snapshot())[:-1] + b',"approval":null}'):
            with self.assertRaises(ContractError):
                codec.decode_snapshot(content)

    def test_original_decision_response_uses_generic_approval_without_losing_run_facts(self):
        value = approval_response()
        codec.validate_control_response("decideApproval", 202, value)
        with self.assertRaises(ContractError):
            validate_http_response("decideApproval", 202, value, version=2)
        for operation, case in examples_v2().items():
            if operation != "streamRunEvents":
                codec.validate_control_response(operation, case["status"], case["response"])
        for mutation in ({"run_id": "foreign"}, {"context_revision": 99}, {"version": 2.0}):
            changed = deepcopy(value)
            changed["approval"].update(mutation)
            with self.subTest(mutation=mutation), self.assertRaises(ContractError):
                codec.validate_control_response("decideApproval", 202, changed)
