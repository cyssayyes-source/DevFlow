"""Bounded non-secret profile documents preserve original identities and receipts."""

from copy import deepcopy
import json
import traceback
import unittest

from contracts.desktop_profiles_v1 import (
    KINDS, MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, SCHEMA_URI,
    profiles_from_json, profiles_to_json, validate_profiles,
)
from contracts.validation import ContractError, validate


MAX_VERSION = 9007199254740991


def proposal(*, config_id="config_one", version=1, provider="openai"):
    return {
        "config_id": config_id, "expected_version": None if version == 1 else version - 1,
        "provider_id": provider, "endpoint": "https://provider.example/v1",
        "credential_ref": "credential_one", "model_id": "model_one",
        "thinking": provider == "deepseek", "streaming": True,
    }


def record(*, config_id="config_one", version=1, provider="openai", status="current"):
    selected = proposal(config_id=config_id, version=version, provider=provider)
    api_profile = "openai.responses.v1" if provider == "openai" else "deepseek.chat-completions.v1"
    return {
        "proposal": selected,
        "provider_binding": {
            "config_id": config_id, "config_version": version, "provider_id": provider,
            "api_profile": api_profile, "endpoint": selected["endpoint"],
            "credential_ref": selected["credential_ref"], "purpose": "generation", "trusted_local_development": False,
        },
        "model_profile": {
            "provider_id": provider, "model_id": selected["model_id"], "api_profile": api_profile,
            "config_version": version, "adapter_version": "langchain_models_v1", "capability_version": "desktop-readonly-v1",
        },
        "profile_id": "desktop_profile", "profile_version": version, "profile_sha256": "a" * 64,
        "policy": {"policy_id": "desktop-readonly-v1", "version": 1,
                   "max_output_tokens": 4096, "timeout_seconds": 60, "max_tool_calls": 4},
        "tool_catalog": {"catalog_id": "catalog_one", "version": 1, "catalog_digest": "b" * 64,
                         "manifest_ref": {"artifact_id": "artifact_one", "sha256": "c" * 64,
                                          "size_bytes": 100, "classification": "restricted_raw"}},
        "capabilities": ["workspace_read"], "created_at": "2026-12-07T00:00:00Z", "status": status,
        "revoked_at": "2026-12-07T00:01:00Z" if status == "revoked" else None,
    }


def receipt(*, action="register", config_id="config_one", version=1):
    return {"action": action, "idempotency_key": "original_key", "config_id": config_id,
            "config_version": version, "profile_sha256": "a" * 64, "completed_at": "2026-12-07T00:01:00Z"}


def envelope():
    return {"instance_id": "desktop_instance", "selection_mode": "current_on_prepare"}


def documents():
    instance = {"instance_id": "desktop_instance"}
    return {
        "Proposal": proposal(),
        "RegisterRequest": instance | {"idempotency_key": "original_key", "proposal": proposal()},
        "RevokeRequest": instance | {"idempotency_key": "revoke_key", "config_id": "config_one", "expected_version": 1},
        "GetRequest": instance | {"config_id": "config_one", "version": None},
        "ListRequest": instance | {"after": "", "limit": 50},
        "HistoryRequest": instance | {"config_id": "config_one", "after_version": 0, "limit": 50},
        "ProfileRecord": record(),
        "MutationReceipt": receipt(),
        "MutationResult": envelope() | {"receipt": receipt(), "record": record()},
        "RecordResult": envelope() | {"record": record()},
        "ProfilePage": envelope() | {"items": [record()], "next_after": "config_one"},
        "ProfileHistory": envelope() | {"config_id": "config_one", "items": [record()], "next_after_version": 1},
        "Error": {"error_code": "DESKTOP_PROFILE_UNAVAILABLE"},
    }


class DesktopProfilesTests(unittest.TestCase):
    def test_all_kinds_roundtrip_with_stable_canonical_bytes(self):
        self.assertEqual(set(documents()), KINDS)
        for kind, value in documents().items():
            with self.subTest(kind=kind):
                encoded = profiles_to_json(kind, value)
                self.assertEqual(profiles_from_json(kind, encoded), value)
                self.assertEqual(profiles_to_json(kind, dict(reversed(list(value.items())))), encoded)
        for provider in ("openai", "deepseek"):
            for version in (1, 2, MAX_VERSION):
                for status in ("current", "historical", "revoked"):
                    validate_profiles("ProfileRecord", record(provider=provider, version=version, status=status))
        for mode in ("registered_only", "current_on_prepare"):
            validate_profiles("RecordResult", envelope() | {"selection_mode": mode, "record": None})
        value = record()
        value["proposal"]["model_id"] = value["model_profile"]["model_id"] = "\u6a21\u578b"
        self.assertIn("\u6a21\u578b".encode(), profiles_to_json("ProfileRecord", value))
        self.assertEqual(profiles_from_json("ProfileRecord", profiles_to_json("ProfileRecord", value)), value)

    def test_all_objects_are_closed_and_all_fields_required(self):
        for kind, value in documents().items():
            with self.subTest(kind=kind, change="extra"), self.assertRaises(ContractError):
                validate_profiles(kind, value | {"secret": "FAKE_SECRET"})
            for field in value:
                changed = dict(value)
                del changed[field]
                with self.subTest(kind=kind, missing=field), self.assertRaises(ContractError):
                    validate_profiles(kind, changed)
        for container in ("proposal", "provider_binding", "model_profile", "policy", "tool_catalog"):
            value = record()
            value[container]["credential_env"] = "FAKE_ENV"
            with self.subTest(container=container), self.assertRaises(ContractError):
                validate_profiles("ProfileRecord", value)
        value = record()
        value["tool_catalog"]["manifest_ref"]["secret"] = "FAKE_SECRET"
        with self.assertRaises(ContractError):
            validate_profiles("ProfileRecord", value)

    def test_proposal_types_and_integer_boundaries(self):
        for value in (None, 1, MAX_VERSION - 1):
            validate_profiles("Proposal", proposal() | {"expected_version": value})
        for field in ("thinking", "streaming"):
            for value in (0, 1, None, "false", 1.0):
                with self.subTest(field=field, value=value), self.assertRaises(ContractError):
                    validate_profiles("Proposal", proposal(provider="deepseek") | {field: value})
        for value in (True, False, 1.0, 0, -1, MAX_VERSION):
            with self.subTest(expected_version=value), self.assertRaises(ContractError):
                validate_profiles("Proposal", proposal() | {"expected_version": value})
        for value in ("unknown", "OpenAI", "anthropic", True):
            with self.subTest(provider=value), self.assertRaises(ContractError):
                validate_profiles("Proposal", proposal() | {"provider_id": value})
        with self.assertRaises(ContractError):
            validate_profiles("Proposal", proposal() | {"thinking": True})
        for value in (False, True):
            validate_profiles("Proposal", proposal(provider="deepseek") | {"thinking": value})

    def test_request_versions_limits_and_identity_bounds(self):
        for kind, field in (("RevokeRequest", "expected_version"), ("GetRequest", "version")):
            for value in (1, MAX_VERSION):
                validate_profiles(kind, documents()[kind] | {field: value})
            for value in (0, -1, True, False, 1.0, MAX_VERSION + 1):
                with self.subTest(kind=kind, value=value), self.assertRaises(ContractError):
                    validate_profiles(kind, documents()[kind] | {field: value})
        for kind in ("ListRequest", "HistoryRequest"):
            for value in (0, 51, True, False, 1.0):
                with self.subTest(kind=kind, limit=value), self.assertRaises(ContractError):
                    validate_profiles(kind, documents()[kind] | {"limit": value})
            validate_profiles(kind, documents()[kind] | {"limit": 1})
        for value in (0, MAX_VERSION):
            validate_profiles("HistoryRequest", documents()["HistoryRequest"] | {"after_version": value})
        for value in (-1, True, False, 0.0, MAX_VERSION + 1, None):
            with self.subTest(after_version=value), self.assertRaises(ContractError):
                validate_profiles("HistoryRequest", documents()["HistoryRequest"] | {"after_version": value})
        for field in ("config_id", "credential_ref"):
            for value in ("", "x" * 129, "ref/name", "ref value", "ref\n"):
                with self.subTest(field=field, value=value), self.assertRaises(ContractError):
                    validate_profiles("Proposal", proposal() | {field: value})
        for value in ("", "x" * 129):
            with self.assertRaises(ContractError):
                validate_profiles("RegisterRequest", documents()["RegisterRequest"] | {"idempotency_key": value})
        for value in ("", "x" * 257):
            with self.assertRaises(ContractError):
                validate_profiles("Proposal", proposal() | {"model_id": value})
        for value in (None, "bad\n", "x" * 129):
            with self.assertRaises(ContractError):
                validate_profiles("ListRequest", documents()["ListRequest"] | {"after": value})

    def test_https_sdk_endpoint_validation_does_not_normalize_the_proposal(self):
        valid = ("https://example.com", "HTTPS://EXAMPLE.COM:443/v1/", "https://example.com:8443/api/v1",
                 "https://localhost/v1", "https://127.0.0.1/v1", "https://[::1]:443/v1", "https://[2001:db8::1]/v1",
                 "https://xn--bcher-kva.example/v1", "https://example.com/" + "x" * 2028)
        for endpoint in valid:
            value = proposal() | {"endpoint": endpoint}
            with self.subTest(endpoint=endpoint[:50]):
                self.assertEqual(profiles_from_json("Proposal", profiles_to_json("Proposal", value)), value)
        invalid = ("http://localhost/v1", "file:///path", "//provider.example/v1", "https:///v1",
                   "https://user:password@example.com/v1", "https://user@example.com", "https://example.com?q=secret",
                   "https://example.com#secret", "https://example.com/%2f", "https://example.com\\x",
                   "https://example.com/v1\n", " https://example.com", "https://\u6a21\u578b.example",
                   "https://example.com:0", "https://example.com:65536", "https://example.com:",
                   "https://example.com:notaport", "https://example.com/../v1", "https://example.com/./v1",
                   "https://example.com//v1", "https://example.com/v1;param", "https://example.com./v1",
                   "https://-example.com", "https://a..example", "https://1.2.3", "https://0x7f000001",
                   "https://[::1", "https://[v1.foo]/v1", "https://example.com/" + "x" * 2029)
        for endpoint in invalid:
            with self.subTest(endpoint=endpoint[:50]), self.assertRaises(ContractError):
                validate_profiles("Proposal", proposal() | {"endpoint": endpoint})

    def test_record_binds_original_proposal_model_configuration_and_version(self):
        changes = (
            ("proposal", "config_id", "replacement"), ("proposal", "credential_ref", "replacement"),
            ("proposal", "endpoint", "https://other.example/v1"), ("proposal", "expected_version", 1),
            ("proposal", "model_id", "replacement"), ("proposal", "provider_id", "deepseek"),
            ("provider_binding", "config_id", "replacement"), ("provider_binding", "config_version", 2),
            ("provider_binding", "credential_ref", "replacement"), ("provider_binding", "purpose", "probe"),
            ("provider_binding", "trusted_local_development", True),
            ("model_profile", "config_version", 2), ("model_profile", "api_profile", "deepseek.chat-completions.v1"),
            ("model_profile", "model_id", "replacement"),
        )
        for container, field, replacement in changes:
            value = record()
            value[container][field] = replacement
            with self.subTest(container=container, field=field), self.assertRaises(ContractError):
                validate_profiles("ProfileRecord", value)
        for field, replacement in (("profile_version", 2), ("profile_sha256", "A" * 64),
                                   ("profile_sha256", "a" * 64 + "\n"), ("profile_id", "profile\n")):
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_profiles("ProfileRecord", record() | {field: replacement})
        validate_profiles("ProfileRecord", record() | {"profile_sha256": "f" * 64})

    def test_policy_preserves_original_values_without_claiming_current_authorization(self):
        original = record(status="historical")
        original["policy"] = {"policy_id": "original_policy", "version": 2,
            "max_output_tokens": 2048, "timeout_seconds": 59, "max_tool_calls": 3}
        original["model_profile"]["adapter_version"] = "official_sdk_v1"
        original["model_profile"]["capability_version"] = "original_policy"
        original["capabilities"] = ["workspace_read", "workspace_write"]
        self.assertEqual(profiles_from_json("ProfileRecord", profiles_to_json("ProfileRecord", original)), original)
        for field, replacement in (("policy_id", ""), ("version", 0), ("version", MAX_VERSION + 1),
                                   ("max_output_tokens", 0), ("max_output_tokens", 1048577),
                                   ("timeout_seconds", 0), ("timeout_seconds", 3601),
                                   ("max_tool_calls", 0), ("max_tool_calls", 129)):
            value = record()
            value["policy"][field] = replacement
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_profiles("ProfileRecord", value)
        for capabilities in ([""], ["workspace_read", "workspace_read"], ["x" + str(i) for i in range(1025)]):
            with self.subTest(capabilities=capabilities), self.assertRaises(ContractError):
                validate_profiles("ProfileRecord", record() | {"capabilities": capabilities})
        for status in ("current", "historical"):
            with self.subTest(status=status), self.assertRaises(ContractError):
                validate_profiles("ProfileRecord", record(status=status) | {"revoked_at": "2026-12-07T00:01:00Z"})
        with self.assertRaises(ContractError):
            validate_profiles("ProfileRecord", record(status="revoked") | {"revoked_at": None})
        with self.assertRaises(ContractError):
            validate_profiles("ProfileRecord", record() | {"created_at": "2026-12-07T00:00:00"})
        for mode in ("active", "authorized", "dispatch_ready"):
            with self.assertRaises(ContractError):
                validate_profiles("RecordResult", envelope() | {"selection_mode": mode, "record": record()})

    def test_response_counters_reject_boolean_and_float_equivalence(self):
        paths = (("profile_version",), ("provider_binding", "config_version"), ("model_profile", "config_version"),
                 ("policy", "version"), ("policy", "max_output_tokens"), ("policy", "timeout_seconds"),
                 ("policy", "max_tool_calls"), ("tool_catalog", "version"), ("tool_catalog", "manifest_ref", "size_bytes"))
        for path in paths:
            for replacement in (True, False, 1.0):
                value = record()
                target = value
                for key in path[:-1]:
                    target = target[key]
                target[path[-1]] = replacement
                with self.subTest(path=path, replacement=replacement), self.assertRaises(ContractError):
                    validate_profiles("ProfileRecord", value)
        body = profiles_to_json("RevokeRequest", documents()["RevokeRequest"])
        for number in (b"1.0", b"1e0"):
            with self.assertRaises(ContractError):
                profiles_from_json("RevokeRequest", body.replace(b'"expected_version":1', b'"expected_version":' + number))

    def test_mutation_receipt_is_exact_but_status_can_have_advanced(self):
        validate_profiles("MutationResult", envelope() | {"receipt": None, "record": None})
        for action in ("register", "revoke"):
            for status in ("current", "historical", "revoked"):
                validate_profiles("MutationResult", envelope() | {"receipt": receipt(action=action), "record": record(status=status)})
        for value in ({"receipt": None, "record": record()}, {"receipt": receipt(), "record": None}):
            with self.assertRaises(ContractError):
                validate_profiles("MutationResult", envelope() | value)
        for field, replacement in (("config_id", "replacement"), ("config_version", 2), ("profile_sha256", "b" * 64)):
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_profiles("MutationResult", envelope() | {"receipt": receipt() | {field: replacement}, "record": record()})
        for replacement in (True, False, 1.0, 0, MAX_VERSION + 1):
            with self.subTest(version=replacement), self.assertRaises(ContractError):
                validate_profiles("MutationReceipt", receipt() | {"config_version": replacement})

    def test_current_page_requires_sorted_unique_heads_and_exact_last_cursor(self):
        items = [record(config_id="config_a"), record(config_id="config_b", status="revoked")]
        for cursor in (None, "config_b"):
            validate_profiles("ProfilePage", envelope() | {"items": items, "next_after": cursor})
        validate_profiles("ProfilePage", envelope() | {"items": [], "next_after": None})
        invalid = ((items[::-1], None), ([items[0], deepcopy(items[0])], None), (items, "config_a"),
                   ([], "config_a"), ([record(status="historical")], None))
        for values, cursor in invalid:
            with self.subTest(cursor=cursor, count=len(values)), self.assertRaises(ContractError):
                validate_profiles("ProfilePage", envelope() | {"items": values, "next_after": cursor})
        fifty = [record(config_id=f"config_{index:02d}") for index in range(50)]
        validate_profiles("ProfilePage", envelope() | {"items": fifty, "next_after": None})
        with self.assertRaises(ContractError):
            validate_profiles("ProfilePage", envelope() | {"items": fifty + [record(config_id="config_50")], "next_after": None})

    def test_history_requires_one_configuration_in_increasing_version_order(self):
        base = envelope() | {"config_id": "config_one"}
        items = [record(version=1, status="historical"), record(version=3, status="revoked")]
        for cursor in (None, 3):
            validate_profiles("ProfileHistory", base | {"items": items, "next_after_version": cursor})
        validate_profiles("ProfileHistory", base | {"items": [], "next_after_version": None})
        invalid = ((items[::-1], None), ([items[0], deepcopy(items[0])], None), (items, 1), ([], 1),
                   ([record(config_id="other")], None), (items, True), (items, 3.0))
        for values, cursor in invalid:
            with self.subTest(cursor=cursor, count=len(values)), self.assertRaises(ContractError):
                validate_profiles("ProfileHistory", base | {"items": values, "next_after_version": cursor})
        fifty = [record(version=index + 1, status="historical") for index in range(50)]
        validate_profiles("ProfileHistory", base | {"items": fifty, "next_after_version": 50})
        with self.assertRaises(ContractError):
            validate_profiles("ProfileHistory", base | {"items": fifty + [record(version=51)], "next_after_version": None})

    def test_request_and_response_limits_apply_before_decode_and_after_encoding(self):
        for kind, limit in (("GetRequest", MAX_REQUEST_BYTES), ("RecordResult", MAX_RESPONSE_BYTES)):
            value = documents()[kind]
            body = profiles_to_json(kind, value)
            padded = body + b" " * (limit - len(body))
            self.assertEqual(profiles_from_json(kind, padded), value)
            with self.assertRaises(ContractError):
                profiles_from_json(kind, padded + b" ")
        items = []
        for index in range(50):
            value = record(config_id=f"config_{index:02d}")
            value["proposal"]["endpoint"] = value["provider_binding"]["endpoint"] = "https://example.com/" + "x" * 2028
            value["proposal"]["model_id"] = value["model_profile"]["model_id"] = "\x01" * 256
            items.append(value)
        value = envelope() | {"items": items, "next_after": None}
        validate(SCHEMA_URI, value, "ProfilePage")
        self.assertGreater(len(json.dumps(value).encode()), MAX_RESPONSE_BYTES)
        for operation in (validate_profiles, profiles_to_json):
            with self.assertRaises(ContractError):
                operation("ProfilePage", value)

    def test_strict_json_rejects_duplicate_members_and_never_echoes_values(self):
        marker = "FAKE_SENSITIVE_MARKER"
        invalid = (
            b'{"secret":"' + marker.encode() + b'","secret":"replacement"}',
            b'{"proposal":{"endpoint":"' + marker.encode() + b'","endpo\\u0069nt":"replacement"}}',
            b'{"secret":"' + marker.encode() + b'",}', b'{"secret":NaN}', b'{"secret":Infinity}',
            b'{"secret":"\\ud800"}', b"\xff", b"{} trailing", b"[" * 66 + b"]" * 66,
            "{}", bytearray(b"{}"), None,
        )
        for document in invalid:
            with self.subTest(document_type=type(document).__name__):
                try:
                    profiles_from_json("RegisterRequest", document)
                except ContractError as error:
                    self.assertEqual(str(error), "Invalid desktop profile document")
                    self.assertNotIn(marker, "".join(traceback.format_exception(error)))
                    self.assertIsNone(error.__cause__)
                    self.assertIsNone(error.__context__)
                else:
                    self.fail("Malformed profile document accepted")
        for value in ({marker: marker}, [marker], proposal() | {"secret": marker}):
            with self.assertRaises(ContractError) as caught:
                profiles_to_json("Proposal", value)
            self.assertEqual(str(caught.exception), "Invalid desktop profile document")
            self.assertIsNone(caught.exception.__context__)
        for operation in (validate_profiles, profiles_to_json):
            with self.assertRaises(ContractError):
                operation("Unknown", {})
        with self.assertRaises(ContractError):
            profiles_from_json("Unknown", b"{}")

    def test_error_is_only_a_fixed_safe_code(self):
        validate_profiles("Error", {"error_code": "A" + "_1" * 63 + "Z"})
        for code in ("", "A" * 129, "PRIVATE VALUE", "A\n", "lowercase", "A/B", "A:VALUE", True):
            with self.subTest(code=code), self.assertRaises(ContractError):
                validate_profiles("Error", {"error_code": code})


if __name__ == "__main__":
    unittest.main()
