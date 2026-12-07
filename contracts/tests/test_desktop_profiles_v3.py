"""The combined catalog uses a new domain while old profile readers stay frozen."""

from copy import deepcopy
import unittest

from contracts import desktop_profiles_v2 as old, desktop_profiles_v3 as new
from contracts.tests import test_desktop_profiles_v2 as fixtures
from contracts.tests import test_desktop_profiles as base
from contracts.validation import ContractError


def combined(**kwargs):
    value = fixtures.record(**kwargs)
    value["model_profile"]["capability_version"] = "desktop-agent-logical-v1"
    value["policy"]["policy_id"] = "desktop-agent-logical-v1"
    value["capabilities"] = ["workspace_read", "workspace_write", "process_execute"]
    return value


def envelope():
    return fixtures.envelope() | {"contract_version": new.CONTRACT_VERSION}


class DesktopProfilesV3Tests(unittest.TestCase):
    def test_all_operations_roundtrip_with_original_nonsecret_request_shape(self):
        for kind, value in base.documents().items():
            if kind == "ProfileRecord":
                value = combined()
            elif kind in {"MutationResult", "RecordResult"}:
                value = value | envelope() | {"record": combined()}
            elif kind in {"ProfilePage", "ProfileHistory"}:
                value = value | envelope() | {"items": [combined()]}
            with self.subTest(kind=kind):
                encoded = new.profiles_to_json(kind, value)
                self.assertEqual(new.profiles_from_json(kind, encoded), value)
                if kind.endswith("Request") or kind in {"Error", "MutationReceipt", "Proposal"}:
                    self.assertEqual(encoded, old.profiles_to_json(kind, value))
                else:
                    with self.assertRaises(ContractError):
                        old.validate_profiles(kind, value)

    def test_history_preserves_budget_and_both_logical_policies_without_reinterpretation(self):
        records = [fixtures.record(logical=False, status="historical"),
            fixtures.record(version=2, status="historical"), combined(version=3)]
        value = envelope() | {"config_id": "config_one", "items": records, "next_after_version": None}
        self.assertEqual(new.profiles_from_json("ProfileHistory", new.profiles_to_json("ProfileHistory", value)), value)
        for policy in ("desktop-readonly-logical-v1", "unknown-policy"):
            changed = deepcopy(records[-1])
            changed["policy"]["policy_id"] = policy
            with self.subTest(policy=policy), self.assertRaises(ContractError):
                new.validate_profiles("ProfileRecord", changed)
        for record in records[:2]:
            self.assertEqual(new.profiles_to_json("ProfileRecord", record), old.profiles_to_json("ProfileRecord", record))

    def test_exact_types_unknown_fields_capacity_and_receipt_binding_remain_strict(self):
        for changes in ({"profile_version": True}, {"profile_version": 1.0}, {"secret": "forbidden"},
                        {"limits_mode": "budget.v1"}):
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                new.validate_profiles("ProfileRecord", combined() | changes)
        value = envelope() | {"record": combined(), "receipt": base.receipt(version=2)}
        with self.assertRaises(ContractError):
            new.validate_profiles("MutationResult", value)
        with self.assertRaises(ContractError):
            new.profiles_from_json("RegisterRequest", b" " * (new.MAX_REQUEST_BYTES + 1))
        with self.assertRaises(ContractError):
            new.profiles_from_json("Error", b'{"error_code":"ONE","error_code":"TWO"}')


if __name__ == "__main__":
    unittest.main()
