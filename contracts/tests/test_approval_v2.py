"""Generic approval display identity does not change historical API readers."""

from copy import deepcopy
import unittest

from contracts.tests.test_api import approval_example
from contracts.validation import ContractError, validate


SCHEMA = "../approval-v2/approval.schema.json"


class CatalogApprovalContractTests(unittest.TestCase):
    def test_generic_review_and_projection_preserve_old_shape(self):
        for name in ("execute_process", "apply_patch", "write_file", "edit_file", "native.write_file", "mcp.local.operation"):
            approval = approval_example()
            approval["review"].update(tool_name=name, tool_version=3)
            with self.subTest(name=name):
                validate(SCHEMA, approval["review"], "ApprovalReview", version=2)
                validate(SCHEMA, approval, "Approval", version=2)

    def test_historical_api_still_refuses_new_names(self):
        approval = approval_example()
        for version in (1, 2):
            validate("api.schema.json", approval, "Approval", version=version)
            changed = deepcopy(approval)
            changed["review"]["tool_name"] = "write_file"
            with self.subTest(version=version), self.assertRaises(ContractError):
                validate("api.schema.json", changed, "Approval", version=version)

    def test_generic_review_keeps_required_closed_bounded_fields(self):
        original = approval_example()["review"]
        mutations = ({"tool_name": ""}, {"tool_name": "a" * 257}, {"tool_name": "../tool"},
            {"tool_version": 0}, {"tool_version": True}, {"tool_version": 1.5},
            {"extra": "unrecognized"}, {"cwd": "../escape"}, {"permissions": []},
            {"permissions": [{"capability": "unknown", "scope": "workspace", "description": "unknown"}]})
        for mutation in mutations:
            with self.subTest(mutation=mutation), self.assertRaises(ContractError):
                validate(SCHEMA, {**original, **mutation}, "ApprovalReview", version=2)
        for name in original:
            incomplete = {key: value for key, value in original.items() if key != name}
            with self.subTest(missing=name), self.assertRaises(ContractError):
                validate(SCHEMA, incomplete, "ApprovalReview", version=2)

    def test_generic_projection_retains_decision_and_timestamp_invariants(self):
        for changes in ({"status": "approved", "decision": None}, {"status": "denied", "decision": "approve"},
                        {"status": "approved", "decision": "approve"}, {"decision": "approve"}):
            approval = {**approval_example(), **changes}
            approval["review"]["tool_name"] = "write_file"
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate(SCHEMA, approval, "Approval", version=2)


if __name__ == "__main__":
    unittest.main()
