from copy import deepcopy
import unittest

from contracts.approval_display_v1 import approval_display_from_json, approval_display_to_json
from contracts.validation import ContractError, ROOT, read_json


class ApprovalDisplayContractTests(unittest.TestCase):
    def test_shared_fixture_roundtrip_and_complete_structure(self):
        fixture = read_json(ROOT / "fixtures/approval-display-v1/complete.json")
        content = approval_display_to_json(fixture)
        self.assertEqual(approval_display_from_json(content), fixture)
        for mutation in (lambda value: value.update(complete=False),
                         lambda value: value["fields"].pop(),
                         lambda value: value["fields"][0].update(path="/operations/1/path"),
                         lambda value: value["containers"][0].update(size=3.0)):
            invalid = deepcopy(fixture)
            mutation(invalid)
            with self.assertRaises(ContractError):
                approval_display_to_json(invalid)
        with self.assertRaises(ContractError):
            approval_display_from_json(content.replace(b'"size":3', b'"size":3e0'))

    def test_pointer_requires_slash_but_preserves_newline_object_key(self):
        value = {"format": "devflow.approval-display.v1", "arguments_hash": "a" * 64,
                 "redaction_policy_version": "policy-v1", "complete": True,
                 "containers": [{"path": "", "type": "object", "size": 1}],
                 "fields": [{"path": "\n", "value": {"type": "null"}}]}
        with self.assertRaises(ContractError):
            approval_display_to_json(value)
        value["fields"][0]["path"] = "/\n"
        self.assertEqual(approval_display_from_json(approval_display_to_json(value)), value)

    def test_float_lexemes_cannot_silently_underflow_or_lose_precision(self):
        value = {"format": "devflow.approval-display.v1", "arguments_hash": "a" * 64,
                 "redaction_policy_version": "policy-v1", "complete": True,
                 "containers": [{"path": "", "type": "object", "size": 1}],
                 "fields": [{"path": "/value", "value": {"type": "number", "value": 0.1}}]}
        content = approval_display_to_json(value)
        for number in (b"1e-400", b"0.100000000000000005", b"1e400", b"9007199254740991.1"):
            with self.subTest(number=number), self.assertRaises(ContractError):
                approval_display_from_json(content.replace(b'"value":0.1', b'"value":' + number))
        for number in (b"0.10", b"1e-1", b"0.100"):
            self.assertEqual(approval_display_from_json(content.replace(b'"value":0.1', b'"value":' + number)), value)


if __name__ == "__main__":
    unittest.main()
