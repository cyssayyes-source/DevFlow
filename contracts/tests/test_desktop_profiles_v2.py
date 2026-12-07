"""Logical registration stays distinct from legacy profile history and wire."""

from copy import deepcopy
import unittest

from contracts import desktop_profiles_v1 as old, desktop_profiles_v2 as new
from contracts.tests import test_desktop_profiles as fixtures
from contracts.validation import ContractError


def record(*, logical=True, **kwargs):
    value = fixtures.record(**kwargs)
    value["limits_mode"] = "loop_only.v1" if logical else "budget.v1"
    if logical:
        value["model_profile"]["adapter_version"] = "langchain_attempt_v1"
        value["model_profile"]["capability_version"] = "desktop-readonly-logical-v1"
        value["policy"]["policy_id"] = "desktop-readonly-logical-v1"
    return value


def envelope():
    return fixtures.envelope() | {"contract_version": new.CONTRACT_VERSION, "registration_mode": "loop_only.v1"}


class DesktopProfilesV2Tests(unittest.TestCase):
    def test_all_kinds_roundtrip_and_nonsecret_requests_keep_original_shape(self):
        documents = fixtures.documents()
        for kind, value in documents.items():
            if kind == "ProfileRecord":
                value = record()
            elif kind in {"MutationResult", "RecordResult"}:
                value = value | envelope() | {"record": record()}
            elif kind in {"ProfilePage", "ProfileHistory"}:
                value = value | envelope() | {"items": [record()]}
            with self.subTest(kind=kind):
                encoded = new.profiles_to_json(kind, value)
                self.assertEqual(new.profiles_from_json(kind, encoded), value)
                self.assertEqual(new.profiles_to_json(kind, dict(reversed(list(value.items())))), encoded)
                with self.assertRaises(ContractError):
                    new.validate_profiles(kind, value | {"credential_env": "FORBIDDEN"})
                for field in value:
                    with self.subTest(field=field), self.assertRaises(ContractError):
                        new.validate_profiles(kind, {key: item for key, item in value.items() if key != field})
            if kind not in {"ProfileRecord", "MutationResult", "RecordResult", "ProfilePage", "ProfileHistory"}:
                self.assertEqual(encoded, old.profiles_to_json(kind, value))

    def test_both_original_modes_are_explicit_and_response_protocols_do_not_mix(self):
        for provider in ("openai", "deepseek"):
            for logical in (True, False):
                for status in ("current", "historical", "revoked"):
                    value = record(provider=provider, logical=logical, status=status)
                    new.validate_profiles("ProfileRecord", value)
                    with self.assertRaises(ContractError):
                        old.validate_profiles("ProfileRecord", value)
                    with self.assertRaises(ContractError):
                        new.validate_profiles("ProfileRecord", fixtures.record(provider=provider, status=status))
        mixed = envelope() | {"config_id": "config_one", "items": [record(logical=False, status="historical"), record(version=2)],
            "next_after_version": None}
        new.validate_profiles("ProfileHistory", mixed)
        for changed in (mixed | {"contract_version": "desktop-profiles.v1"}, mixed | {"registration_mode": "budget.v1"}):
            with self.assertRaises(ContractError):
                new.validate_profiles("ProfileHistory", changed)
        with self.assertRaises(ContractError):
            old.validate_profiles("ProfileHistory", mixed)

    def test_mode_adapter_policy_and_provider_binding_must_match_original_record(self):
        changes = [("limits_mode", "budget.v1"), ("model_profile.adapter_version", "langchain_models_v1"),
            ("model_profile.capability_version", "desktop-readonly-v2"), ("policy.policy_id", "desktop-readonly-v2"),
            ("policy.version", 2), ("provider_binding.config_version", 2), ("model_profile.api_profile", "deepseek.chat-completions.v1"),
            ("profile_version", True), ("profile_version", 1.0), ("policy.timeout_seconds", True),
            ("proposal.expected_version", 0), ("policy.max_loops", 1), ("budget", {}), ("deadline_at", None)]
        for path, change in changes:
            value = record()
            parent = value
            keys = path.split(".")
            for key in keys[:-1]:
                parent = parent[key]
            parent[keys[-1]] = change
            with self.subTest(path=path), self.assertRaises(ContractError):
                new.validate_profiles("ProfileRecord", value)
        old_record = record(logical=False)
        old_record["model_profile"]["capability_version"] = "different"
        with self.assertRaises(ContractError):
            new.validate_profiles("ProfileRecord", old_record)

    def test_receipt_history_and_cursor_binding_remain_strict(self):
        value = envelope() | {"receipt": fixtures.receipt(), "record": record()}
        for changes in ({"receipt": None}, {"record": None},
                        {"receipt": fixtures.receipt(version=2)}, {"record": record(config_id="foreign")}):
            with self.assertRaises(ContractError):
                new.validate_profiles("MutationResult", value | changes)
        page = envelope() | {"items": [record()], "next_after": "config_one"}
        for changes in ({"next_after": "foreign"}, {"items": [record(), record()]},
                        {"items": [record(status="historical")]}, {"items": [], "next_after": "config_one"}):
            with self.assertRaises(ContractError):
                new.validate_profiles("ProfilePage", page | changes)

    def test_wire_limits_and_duplicates_refuse_without_echoing_payload(self):
        for kind, body in (("RegisterRequest", b" " * (new.MAX_REQUEST_BYTES + 1)),
                           ("ProfileRecord", b" " * (new.MAX_RESPONSE_BYTES + 1)),
                           ("Error", b'{"error_code":"ONE","error_code":"TWO"}')):
            with self.assertRaises(ContractError):
                new.profiles_from_json(kind, body)
        value = deepcopy(record())
        value["proposal"]["credential_ref"] = "SENSITIVE MARKER"
        with self.assertRaises(ContractError) as raised:
            new.profiles_to_json("ProfileRecord", value)
        self.assertNotIn("SENSITIVE", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
