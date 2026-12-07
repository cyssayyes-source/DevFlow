import traceback
import unittest

from contracts.desktop_generation_v1 import (
    KINDS, MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES, SCHEMA_URI,
    generation_from_json, generation_to_json, validate_generation,
)
from contracts.validation import ContractError, validate


def intent():
    return {"instance_id": "instance_one", "intent_id": "intent_one", "sha256": "a" * 64,
            "confirmation_scope": "confirmation_scope"}


def request(provider="openai"):
    return {
        "text": "Read the \u6587\u4ef6.", "execution_mode": "controlled_local",
        "model": {"provider_id": provider, "model_id": "model_one", "configuration_ref": "config_one",
                  "api_profile": "openai.responses.v1" if provider == "openai" else "deepseek.chat-completions.v1"},
        "budget": {"max_model_attempts": 10, "max_attempts_per_step": 2, "max_total_tokens": 5000,
                   "max_output_tokens_per_attempt": 500, "max_active_seconds": 60,
                   "deadline_seconds": 600, "max_graph_steps": 100},
        "source_message_ids": ["message_one"],
    }


def prepared(provider="openai"):
    original = request(provider)
    return {
        "instance_id": "desktop_instance", "intent": intent(), "created_at": "2026-12-07T00:00:00Z",
        "expires_at": "2026-12-07T00:05:00Z", "idempotency_key": "key_one", "session_id": "session_one",
        "workspace_id": "workspace_one", "canonical_root": "D:\\projects\\\u5de5\u4f5c\u533a",
        "root_identity": "123:456", "request": original,
        "provider_binding": {
            "config_id": "config_one", "config_version": 1, "provider_id": provider,
            "api_profile": original["model"]["api_profile"], "endpoint": "https://provider.example/v1",
            "credential_ref": "credential_one", "purpose": "generation", "trusted_local_development": False,
        },
        "model_profile": {
            "provider_id": provider, "model_id": "model_one", "api_profile": original["model"]["api_profile"],
            "config_version": 1, "adapter_version": "langchain_models_v1", "capability_version": "capability_one",
        },
        "thinking": False, "streaming": True, "capabilities": ["tool_calls"], "permission_preset": "ask",
        "profile_id": "profile_one", "profile_version": 1,
        "profile_sha256": "b" * 64, "sources": [{"id": "message_one", "version": 2, "content_hash": "c" * 64}],
        "tool_catalog": {"catalog_id": "catalog_one", "version": 1, "catalog_digest": "d" * 64,
                         "manifest_ref": {"artifact_id": "artifact_one", "sha256": "e" * 64,
                                          "size_bytes": 200, "classification": "restricted_raw"}},
        "execution_mode": "controlled_local", "status": status(),
    }


def run():
    return {
        "id": "run_one", "session_id": "session_one", "workspace_id": "workspace_one", "status": "queued",
        "version": 1, "execution_mode": "controlled_local", "pause_status": "active", "pause_generation": 0,
        "received_input_seq": 1, "applied_input_seq": 0, "context_revision": 0,
        "blocking_approval_id": None, "blocking_question_id": None, "last_event_seq": 1,
        "validation_status": "not_run", "retry_of_run_id": None, "created_at": "2026-12-07T00:00:00Z",
        "finished_at": None, "provider_id": "openai", "model_id": "model_one", "api_profile": "openai.responses.v1",
    }


def status():
    return {"instance_id": "desktop_instance", "intent": intent(), "state": "prepared", "expired": False, "confirmable": True,
            "run": None, "credential_state": "absent", "authorization": "unconsumed", "confirmation_id": None,
            "operation_pending": False, "worker_state": "not_received", "execution": "not_started",
            "error_code": None, "observation_id": 1}


def documents():
    return {
        "IntentReference": intent(),
        "PrepareRequest": {"instance_id": "desktop_instance", "session_id": "session_one", "idempotency_key": "key_one",
                           "confirmation_scope": "confirmation_scope", "request": request()},
        "PreparedGeneration": prepared(),
        "ConfirmRequest": {"instance_id": "desktop_instance", "intent": intent(), "confirmation_id": "confirmation_one", "secret": "FAKE_secret!"},
        "ResolveRequest": {"instance_id": "desktop_instance", "intent": intent()},
        "RevokeRequest": {"instance_id": "desktop_instance", "intent": intent(), "expected_run_version": None, "idempotency_key": "key_revoke"},
        "GenerationStatus": status(),
        "Error": {"error_code": "SERVICE_UNAVAILABLE"},
    }


class DesktopGenerationV1Tests(unittest.TestCase):
    def test_all_documents_roundtrip_canonically(self):
        values = documents()
        self.assertEqual(set(values), KINDS)
        for kind, value in values.items():
            with self.subTest(kind=kind):
                encoded = generation_to_json(kind, value)
                self.assertEqual(generation_from_json(kind, encoded), value)
                self.assertEqual(generation_to_json(kind, dict(reversed(list(value.items())))), encoded)
        self.assertIn("\u5de5\u4f5c\u533a".encode(), generation_to_json("PreparedGeneration", prepared()))
        for provider in ("openai", "deepseek"):
            value = prepared(provider)
            validate("api.schema.json", value["request"], "CreateRunRequest", version=2)
            validate("modules.schema.json", value["model_profile"], "ModelProfile", version=2)
            validate_generation("PreparedGeneration", value)
        value = documents()["RevokeRequest"]
        value["expected_run_version"] = 9007199254740991
        validate_generation("RevokeRequest", value)

    def test_all_objects_are_closed_and_required(self):
        for kind, value in documents().items():
            with self.subTest(kind=kind, change="extra"), self.assertRaises(ContractError):
                validate_generation(kind, value | {"extra": "unexpected"})
            for field in value:
                changed = dict(value)
                del changed[field]
                with self.subTest(kind=kind, missing=field), self.assertRaises(ContractError):
                    validate_generation(kind, changed)
        for field in ("intent", "provider_binding", "model_profile", "request", "tool_catalog", "status"):
            value = prepared()
            value[field]["secret"] = "FAKE_MARKER"
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_generation("PreparedGeneration", value)

    def test_secret_printable_ascii_and_exact_length(self):
        for secret in ("!", "~", "".join(chr(code) for code in range(33, 127)), "x" * 4096):
            value = documents()["ConfirmRequest"] | {"secret": secret}
            self.assertEqual(generation_from_json("ConfirmRequest", generation_to_json("ConfirmRequest", value)), value)
        for secret in ("", "x" * 4097, " ", "x ", "x\n", "x\r", "x\t", "\x00", "\x7f", "\u4e2d", True, 1, None):
            value = documents()["ConfirmRequest"] | {"secret": secret}
            with self.subTest(secret_type=type(secret).__name__), self.assertRaises(ContractError):
                validate_generation("ConfirmRequest", value)
            with self.assertRaises(ContractError):
                validate(SCHEMA_URI, value, "ConfirmRequest")

    def test_request_bound_applies_before_decode_and_to_encoded_unicode(self):
        value = documents()["ResolveRequest"]
        body = generation_to_json("ResolveRequest", value)
        document = body + b" " * (MAX_REQUEST_BYTES - len(body))
        self.assertEqual(generation_from_json("ResolveRequest", document), value)
        with self.assertRaises(ContractError):
            generation_from_json("ResolveRequest", document + b" ")
        value = documents()["PrepareRequest"]
        value["request"]["text"] = "\u4e2d" * 6000
        validate(SCHEMA_URI, value, "PrepareRequest")
        for operation in (validate_generation, generation_to_json):
            with self.assertRaises(ContractError):
                operation("PrepareRequest", value)

    def test_response_bound_applies_before_decode_and_after_encoding(self):
        value = prepared()
        body = generation_to_json("PreparedGeneration", value)
        document = body + b" " * (MAX_RESPONSE_BYTES - len(body))
        self.assertEqual(generation_from_json("PreparedGeneration", document), value)
        with self.assertRaises(ContractError):
            generation_from_json("PreparedGeneration", document + b" ")
        value["canonical_root"] = "\x01" * 32768
        value["request"]["text"] = "\x01" * 16384
        validate(SCHEMA_URI, value, "PreparedGeneration")
        with self.assertRaises(ContractError):
            generation_to_json("PreparedGeneration", value)

    def test_budget_versions_and_run_counters_require_exact_integers(self):
        for field in request()["budget"]:
            for number in (True, False, 1.0, 0, 9007199254740992):
                value = documents()["PrepareRequest"]
                value["request"]["budget"][field] = number
                with self.subTest(budget=field, number=number), self.assertRaises(ContractError):
                    validate_generation("PrepareRequest", value)
        for field in ("provider_binding", "model_profile"):
            for number in (True, False, 1.0, 0, 9007199254740992):
                value = prepared()
                value[field]["config_version"] = number
                with self.subTest(field=field, number=number), self.assertRaises(ContractError):
                    validate_generation("PreparedGeneration", value)
        for number in (True, False, 1.0, 0, 9007199254740992):
            value = documents()["RevokeRequest"] | {"expected_run_version": number}
            with self.subTest(expected_run_version=number), self.assertRaises(ContractError):
                validate_generation("RevokeRequest", value)
        for field in ("version", "pause_generation", "received_input_seq", "applied_input_seq", "context_revision", "last_event_seq"):
            for number in (True, False, 1.0):
                value = documents()["GenerationStatus"] | {"state": "consumed", "run": run()}
                value["run"][field] = number
                with self.subTest(counter=field, number=number), self.assertRaises(ContractError):
                    validate_generation("GenerationStatus", value)
        value = documents()["RevokeRequest"] | {"expected_run_version": 1}
        for literal in (b"1.0", b"1e0"):
            encoded = generation_to_json("RevokeRequest", value).replace(b'"expected_run_version":1', b'"expected_run_version":' + literal)
            with self.assertRaises(ContractError):
                generation_from_json("RevokeRequest", encoded)

    def test_prepared_profile_and_request_bindings_agree(self):
        changes = (("provider_binding", "config_version", 2), ("model_profile", "model_id", "other"),
                   ("provider_binding", "config_id", "other"), ("provider_binding", "purpose", "probe"),
                   ("provider_binding", "trusted_local_development", True),
                   ("provider_binding", "trusted_local_development", 0),
                   ("provider_binding", "api_profile", "deepseek.chat-completions.v1"),
                   ("provider_binding", "credential_ref", "ref\n"))
        for container, field, replacement in changes:
            value = prepared()
            value[container][field] = replacement
            with self.subTest(container=container, field=field), self.assertRaises(ContractError):
                validate_generation("PreparedGeneration", value)
        value = prepared()
        del value["request"]["model"]["configuration_ref"]
        validate_generation("PreparedGeneration", value)
        value = prepared()
        value["request"] = request("deepseek")
        with self.assertRaises(ContractError):
            validate_generation("PreparedGeneration", value)

    def test_status_preserves_run_shape_and_invariants(self):
        for state in ("prepared", "revoked"):
            value = documents()["GenerationStatus"] | {"state": state}
            validate_generation("GenerationStatus", value)
            with self.assertRaises(ContractError):
                validate_generation("GenerationStatus", value | {"run": run()})
        value = documents()["GenerationStatus"] | {"state": "consumed", "run": run(), "authorization": "active",
                                                    "credential_state": "installed", "execution": "started"}
        validate_generation("GenerationStatus", value)
        with self.assertRaises(ContractError):
            validate_generation("GenerationStatus", value | {"run": None})
        value["run"]["applied_input_seq"] = 2
        with self.assertRaises(ContractError):
            validate_generation("GenerationStatus", value)
        value["run"] = run() | {"status": "succeeded", "finished_at": "2026-12-07T00:01:00Z", "result_message_id": "result_one"}
        with self.assertRaises(ContractError):
            validate_generation("GenerationStatus", value)

    def test_status_observations_and_source_catalog_integer_fields(self):
        for field, replacement in (("observation_id", 0), ("observation_id", True), ("observation_id", 1.0),
                                   ("error_code", "PRIVATE VALUE"), ("error_code", "FIXED_CODE\n"),
                                   ("expired", 0), ("confirmation_id", ""), ("worker_state", "pending"),
                                   ("execution", "ready")):
            with self.subTest(field=field, replacement=replacement), self.assertRaises(ContractError):
                validate_generation("GenerationStatus", status() | {field: replacement})
        for worker_state in ("not_received", "running", "finished", "unavailable"):
            for execution in ("not_started", "starting", "started", "failed", "unavailable"):
                validate_generation("GenerationStatus", status() | {"worker_state": worker_state, "execution": execution,
                    "error_code": "GENERATION_UNAVAILABLE", "confirmation_id": "confirmation_one", "expired": True})
        for number in (True, False, 1.0):
            for field in ("source", "catalog", "artifact"):
                value = prepared()
                if field == "source":
                    value["sources"][0]["version"] = number
                elif field == "catalog":
                    value["tool_catalog"]["version"] = number
                else:
                    value["tool_catalog"]["manifest_ref"]["size_bytes"] = number
                with self.subTest(field=field, number=number), self.assertRaises(ContractError):
                    validate_generation("PreparedGeneration", value)

    def test_desktop_instance_is_distinct_from_origin_and_summary_matches_status(self):
        for kind in ("ConfirmRequest", "ResolveRequest", "RevokeRequest", "PreparedGeneration", "GenerationStatus"):
            value = documents()[kind]
            self.assertNotEqual(value["instance_id"], value["intent"]["instance_id"])
            validate_generation(kind, value)
        for field, replacement in (("instance_id", "other_desktop"), ("intent", intent() | {"intent_id": "other_intent"})):
            value = prepared()
            value["status"][field] = replacement
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_generation("PreparedGeneration", value)
        value = prepared() | {"execution_mode": "isolated_container"}
        with self.assertRaises(ContractError):
            validate_generation("PreparedGeneration", value)
        value = prepared()
        value["sources"] = []
        with self.assertRaises(ContractError):
            validate_generation("PreparedGeneration", value)
        value["request"].pop("source_message_ids")
        validate_generation("PreparedGeneration", value)
        value = prepared()
        value["sources"].append({"id": "message_two", "version": 1, "content_hash": "f" * 64})
        value["request"]["source_message_ids"].append("message_two")
        validate_generation("PreparedGeneration", value)
        value["sources"].reverse()
        with self.assertRaises(ContractError):
            validate_generation("PreparedGeneration", value)

    def test_identity_and_collection_bounds(self):
        changes = (("canonical_root", ""), ("canonical_root", "x" * 32769), ("root_identity", "x" * 1025),
                   ("expires_at", "2026-12-07T00:00:00"), ("profile_sha256", "A" * 64),
                   ("profile_sha256", "a" * 64 + "\n"), ("permission_preset", "allow"),
                   ("capabilities", ["duplicate", "duplicate"]), ("capabilities", [f"cap_{i}" for i in range(129)]),
                   ("thinking", 1))
        for field, replacement in changes:
            with self.subTest(field=field), self.assertRaises(ContractError):
                validate_generation("PreparedGeneration", prepared() | {field: replacement})
        value = prepared() | {"capabilities": [f"cap_{i}" for i in range(128)], "thinking": True}
        validate_generation("PreparedGeneration", value)
        for field in ("config_id", "credential_ref"):
            for replacement in ("", "x" * 257, "/leading", "ref value", "ref\n"):
                changed = prepared()
                changed["provider_binding"][field] = replacement
                with self.subTest(field=field), self.assertRaises(ContractError):
                    validate_generation("PreparedGeneration", changed)

    def test_strict_json_and_non_echoing_errors(self):
        marker = "FAKE_SENSITIVE_MARKER"
        invalid = (
            b'{"secret":"' + marker.encode() + b'","secret":"second"}',
            b'{"secret":"' + marker.encode() + b'","secr\\u0065t":"second"}',
            b'{"secret":"' + marker.encode() + b'",}',
            b'{"secret":NaN}', b'{"secret":Infinity}', b'{"secret":"\\ud800"}',
            b'\xff', b'\xff\xfe{\x00}\x00', b'{} trailing', b"[" * 66 + b"]" * 66,
            "{}", bytearray(b"{}"), None,
        )
        for document in invalid:
            with self.subTest(type=type(document).__name__):
                try:
                    generation_from_json("ConfirmRequest", document)
                except ContractError as error:
                    self.assertEqual(str(error), "Invalid generation document")
                    self.assertNotIn(marker, "".join(traceback.format_exception(error)))
                    self.assertIsNone(error.__cause__)
                    self.assertIsNone(error.__context__)
                else:
                    self.fail("Malformed generation document accepted")
        for value in (documents()["ConfirmRequest"] | {"secret": marker + "\n"}, {marker: marker}, [marker]):
            with self.assertRaises(ContractError) as caught:
                generation_to_json("ConfirmRequest", value)
            self.assertEqual(str(caught.exception), "Invalid generation document")
            self.assertIsNone(caught.exception.__context__)
        for operation in (validate_generation, generation_to_json):
            with self.assertRaises(ContractError):
                operation("Unknown", {})
        with self.assertRaises(ContractError):
            generation_from_json("Unknown", b"{}")


if __name__ == "__main__":
    unittest.main()
