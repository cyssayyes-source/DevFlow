"""Explicit compaction records preserve old wire and original receipt bindings."""

from copy import deepcopy
import json
import unittest

from contracts import desktop_profiles_v1, desktop_profiles_v2, desktop_profiles_v3, desktop_profiles_v4 as new
from contracts.tests import test_desktop_profiles as base
from contracts.tests import test_desktop_profiles_v2 as logical
from contracts.tests import test_desktop_profiles_v3 as combined
from contracts.validation import ContractError


def record(**kwargs):
    value = combined.combined(**kwargs)
    value["model_profile"]["capability_version"] = "desktop-agent-compaction-v1"
    value["policy"]["policy_id"] = "desktop-agent-compaction-v1"
    value["compaction_policy"] = {"policy_id": "formal-history-auto.v1", "trigger_percent": 80,
                                  "retain_recent_groups": 4}
    value["compaction_instruction"] = {"version": "compaction.v1", "sha256": "d" * 64}
    return value


def envelope():
    return combined.envelope() | {"contract_version": new.CONTRACT_VERSION}


class DesktopProfilesV4Tests(unittest.TestCase):
    def test_all_kinds_roundtrip_and_requests_retain_the_original_wire(self):
        for kind, value in base.documents().items():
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
                for old in (desktop_profiles_v1, desktop_profiles_v2, desktop_profiles_v3):
                    if kind in {"ProfileRecord", "MutationResult", "RecordResult", "ProfilePage", "ProfileHistory"}:
                        with self.assertRaises(ContractError):
                            old.profiles_from_json(kind, encoded)
                    else:
                        self.assertEqual(encoded, old.profiles_to_json(kind, value))
                with self.assertRaises(ContractError):
                    new.validate_profiles(kind, value | {"credential_env": "FORBIDDEN"})
                for field in value:
                    with self.subTest(missing=field), self.assertRaises(ContractError):
                        new.validate_profiles(kind, {key: item for key, item in value.items() if key != field})

    def test_mixed_history_preserves_all_original_profiles_without_new_fields(self):
        records = [logical.record(logical=False, status="historical"),
            logical.record(version=2, status="historical"), combined.combined(version=3, status="historical"),
            record(version=4)]
        value = envelope() | {"config_id": "config_one", "items": records, "next_after_version": None}
        self.assertEqual(new.profiles_from_json("ProfileHistory", new.profiles_to_json("ProfileHistory", value)), value)
        for original in records[:3]:
            self.assertEqual(new.profiles_to_json("ProfileRecord", original),
                             desktop_profiles_v3.profiles_to_json("ProfileRecord", original))
            for field in ("compaction_policy", "compaction_instruction"):
                with self.subTest(field=field), self.assertRaises(ContractError):
                    new.validate_profiles("ProfileRecord", original | {field: records[-1][field]})
        for provider in ("openai", "deepseek"):
            for status in ("current", "historical", "revoked"):
                new.validate_profiles("ProfileRecord", record(provider=provider, status=status))

    def test_compaction_fields_have_exact_types_bounds_and_closed_shapes(self):
        cases = [("compaction_policy.trigger_percent", item) for item in (True, False, 1.0, 0, 101, "80", None)]
        cases += [("compaction_policy.retain_recent_groups", item) for item in (True, False, 4.0, -1, 129, "4", None)]
        cases += [("compaction_policy.policy_id", item) for item in ("other", None, 1)]
        cases += [("compaction_instruction.version", item) for item in ("", " \t\n", "v" * 129, None, True)]
        cases += [("compaction_instruction.sha256", item) for item in
                  ("d" * 63, "d" * 65, "d" * 64 + "\n", "D" * 64, "g" * 64, None)]
        cases += [("compaction_policy.secret", "forbidden"), ("compaction_instruction.body", "forbidden")]
        for path, changed in cases:
            value = record()
            container, field = path.split(".")
            value[container][field] = changed
            with self.subTest(path=path, value=changed), self.assertRaises(ContractError):
                new.validate_profiles("ProfileRecord", value)
        for trigger in (1, 100):
            for retained in (0, 128):
                value = record()
                value["compaction_policy"].update(trigger_percent=trigger, retain_recent_groups=retained)
                value["compaction_instruction"]["version"] = "v" * 128
                new.validate_profiles("ProfileRecord", value)
        for field in ("compaction_policy", "compaction_instruction"):
            for key in record()[field]:
                value = record()
                del value[field][key]
                with self.subTest(container=field, missing=key), self.assertRaises(ContractError):
                    new.validate_profiles("ProfileRecord", value)

    def test_modes_policies_and_original_identity_cannot_be_mixed(self):
        changes = [("limits_mode", "budget.v1"), ("model_profile.adapter_version", "langchain_models_v1"),
            ("model_profile.capability_version", "desktop-agent-logical-v1"),
            ("policy.policy_id", "desktop-agent-logical-v1"), ("policy.version", 2),
            ("provider_binding.config_version", 2), ("proposal.endpoint", "https://different.example/v1"),
            ("model_profile.api_profile", "deepseek.chat-completions.v1"),
            ("profile_version", True), ("profile_version", 1.0), ("revoked_at", "2026-12-07T00:01:00Z"),
            ("graph_version", "not-a-client-choice"), ("policy.max_loops", 10)]
        for path, change in changes:
            value = record()
            parent = value
            keys = path.split(".")
            for key in keys[:-1]:
                parent = parent[key]
            parent[keys[-1]] = change
            with self.subTest(path=path), self.assertRaises(ContractError):
                new.validate_profiles("ProfileRecord", value)
        value = record(status="revoked")
        value["revoked_at"] = None
        with self.assertRaises(ContractError):
            new.validate_profiles("ProfileRecord", value)

    def test_receipt_cursor_and_history_scope_use_original_record(self):
        value = envelope() | {"receipt": base.receipt(), "record": record()}
        for changes in ({"receipt": None}, {"record": None}, {"receipt": base.receipt(version=2)},
                        {"record": record(config_id="foreign")}, {"receipt": base.receipt() | {"profile_sha256": "e" * 64}}):
            with self.subTest(change=changes), self.assertRaises(ContractError):
                new.validate_profiles("MutationResult", value | changes)
        new.validate_profiles("MutationResult", envelope() | {"receipt": None, "record": None})
        page = envelope() | {"items": [record()], "next_after": "config_one"}
        for changes in ({"next_after": "foreign"}, {"items": [record(), record()]},
                        {"items": [record(status="historical")]}, {"items": [], "next_after": "config_one"}):
            with self.assertRaises(ContractError):
                new.validate_profiles("ProfilePage", page | changes)
        history = envelope() | {"config_id": "config_one", "items": [record()], "next_after_version": 1}
        for changes in ({"config_id": "foreign"}, {"items": [record(), record()]}, {"next_after_version": 2}):
            with self.assertRaises(ContractError):
                new.validate_profiles("ProfileHistory", history | changes)

    def test_summary_fingerprints_are_preserved_not_recomputed_as_full_profile(self):
        value = record()
        value["compaction_instruction"] = {"version": "historical-instruction", "sha256": "0" * 64}
        value["profile_sha256"] = "1" * 64
        encoded = new.profiles_to_json("ProfileRecord", value)
        self.assertEqual(new.profiles_from_json("ProfileRecord", encoded), value)
        self.assertNotIn(b'"instruction_body"', encoded)

    def test_response_envelopes_capacity_and_error_body_remain_bounded(self):
        value = envelope() | {"record": record()}
        for changes in ({"contract_version": "desktop-profiles.v3"}, {"registration_mode": "budget.v1"}):
            with self.assertRaises(ContractError):
                new.validate_profiles("RecordResult", value | changes)
        self.assertEqual(new.MAX_REQUEST_BYTES, 16 * 1024)
        self.assertEqual(new.MAX_RESPONSE_BYTES, 256 * 1024)
        rows = [record(config_id=f"config_{index:02}") for index in range(50)]
        for item in rows:
            item["proposal"]["endpoint"] = item["provider_binding"]["endpoint"] = "https://example.com/" + "x" * 2028
            new.validate_profiles("ProfileRecord", item)
        oversized = envelope() | {"items": rows, "next_after": None}
        self.assertGreater(len(json.dumps(oversized, separators=(",", ":")).encode()), new.MAX_RESPONSE_BYTES)
        with self.assertRaises(ContractError):
            new.profiles_to_json("ProfilePage", oversized)
        new.validate_profiles("ProfilePage", oversized | {"items": rows[:25], "next_after": "config_24"})
        for kind, body in (("RegisterRequest", b" " * (new.MAX_REQUEST_BYTES + 1)),
                           ("ProfileRecord", b" " * (new.MAX_RESPONSE_BYTES + 1)),
                           ("Error", b'{"error_code":"ONE","error_code":"TWO"}'),
                           ("Error", b'\xff'),
                           ("Error", b'{"protocol_version":1,"error_code":"ERROR"}')):
            with self.subTest(kind=kind), self.assertRaises(ContractError):
                new.profiles_from_json(kind, body)
        new.validate_profiles("Error", {"error_code": "SERVICE_UNAVAILABLE"})
        changed = deepcopy(record())
        changed["proposal"]["credential_ref"] = "SENSITIVE MARKER"
        with self.assertRaises(ContractError) as raised:
            new.profiles_to_json("ProfileRecord", changed)
        self.assertNotIn("SENSITIVE", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
