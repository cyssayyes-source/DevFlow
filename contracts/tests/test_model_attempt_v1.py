"""Versioned retry envelopes preserve complete original model metadata."""

from copy import deepcopy
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

from contracts import model_attempt_v1 as attempts
from contracts.model_attempt_v1 import (
    CONTRACT_VERSION, KINDS, MAX_ATTEMPT_NUMBER, MAX_DOCUMENT_BYTES, SCHEMA_URI,
    decode_attempt_document, encode_attempt_document, validate_attempt_request,
    validate_agent_attempt_result, validate_attempt_result,
)
from contracts.validation import ContractError, ROOT, read_json, validate


MODEL_SCHEMA = "https://schemas.devflow.invalid/model/v2/model.schema.json"


def documents(attempt_no=101):
    originals = read_json(ROOT / "fixtures/model-v2/valid.json")
    return {kind: {**originals[kind], "contract_version": CONTRACT_VERSION, "attempt_no": attempt_no}
            for kind in KINDS}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


class ModelAttemptTests(unittest.TestCase):
    def assert_invalid(self, kind, value, *, request=None):
        with self.assertRaises(ContractError) as raised:
            encode_attempt_document(kind, value, request=request)
        self.assertEqual(raised.exception.code, "MODEL_ATTEMPT_DOCUMENT_INVALID")
        self.assertEqual(str(raised.exception), "Invalid model attempt document")

    def test_counter_boundaries_roundtrip_without_changing_artifact_protocol(self):
        for ordinal in (1, 100, 101, MAX_ATTEMPT_NUMBER):
            with self.subTest(ordinal=ordinal):
                values = documents(ordinal)
                request = values["ModelAttemptRequest"]
                before = deepcopy(values)
                validate_attempt_request(request)
                validate_attempt_result(values["ModelAttemptResult"], request=request)
                for kind, value in values.items():
                    original = request if kind == "ModelAttemptResult" else None
                    encoded = encode_attempt_document(kind, value, request=original)
                    self.assertEqual(encoded, canonical(value))
                    self.assertEqual(decode_attempt_document(kind, encoded, request=original), value)
                    self.assertEqual(encoded, encode_attempt_document(kind, dict(reversed(list(value.items())))))
                self.assertEqual(values, before)
                self.assertEqual(request["step"]["contract_version"], "model.v2")
                self.assertEqual(values["ModelAttemptResult"]["continuation_ref"]["contract_version"], "model.v2")
                self.assertEqual(values["ModelAttemptResult"]["continuation_ref"]["schema_version"], 2)

    def test_internal_planner_tool_result_keeps_the_original_attempt_binding(self):
        values = documents(MAX_ATTEMPT_NUMBER)
        request, result = values["ModelAttemptRequest"], values["ModelAttemptResult"]
        request["step"]["role"] = result["role"] = result["continuation_ref"]["role"] = "planner"
        result["finish_reason"] = "tool_calls"
        validate_agent_attempt_result(result, request=request)
        with self.assertRaises(ContractError):
            validate_attempt_result(result, request=request)
        for edited in ({**result, "attempt_no": MAX_ATTEMPT_NUMBER + 1},
                       {**result, "attempt_no": MAX_ATTEMPT_NUMBER - 1},
                       {**result, "role": "evaluator"},
                       {**result, "continuation_ref": {**result["continuation_ref"], "role": "actor"}},
                       {**result, "usage": {**result["usage"], "cached_input_tokens": 1.0}},
                       {**result, "contract_version": "model.v2"}):
            with self.subTest(fields=edited.keys()):
                with self.assertRaises(ContractError):
                    validate_agent_attempt_result(edited, request=request)

    def test_old_and_new_envelopes_require_explicit_selection(self):
        originals = read_json(ROOT / "fixtures/model-v2/valid.json")
        for kind in KINDS:
            with self.subTest(kind=kind):
                validate(MODEL_SCHEMA, originals[kind], kind)
                self.assert_invalid(kind, originals[kind])
                with self.assertRaises(ContractError):
                    validate(MODEL_SCHEMA, documents(1)[kind], kind)
                over = {**originals[kind], "attempt_no": 101}
                with self.assertRaises(ContractError):
                    validate(MODEL_SCHEMA, over, kind)
                self.assert_invalid(kind, over)
        request, result = (documents()[key] for key in ("ModelAttemptRequest", "ModelAttemptResult"))
        request["step"]["contract_version"] = CONTRACT_VERSION
        self.assert_invalid("ModelAttemptRequest", request)
        result["continuation_ref"]["contract_version"] = CONTRACT_VERSION
        self.assert_invalid("ModelAttemptResult", result)

    def test_counter_and_all_nested_numbers_are_exact(self):
        for kind in KINDS:
            for invalid in (False, True, 0, -1, 1.0, 101.0, "101", None, MAX_ATTEMPT_NUMBER + 1):
                with self.subTest(kind=kind, invalid=invalid):
                    self.assert_invalid(kind, {**documents()[kind], "attempt_no": invalid})
        for kind, path in (
            ("ModelAttemptRequest", ("execution_epoch",)),
            ("ModelAttemptRequest", ("step", "expected_step_version")),
            ("ModelAttemptRequest", ("step", "context", "based_input_seq")),
            ("ModelAttemptRequest", ("step", "input_ref", "size_bytes")),
            ("ModelAttemptResult", ("tool_catalog", "version")),
            ("ModelAttemptResult", ("continuation_ref", "schema_version")),
            ("ModelAttemptResult", ("usage", "input_tokens")),
        ):
            for invalid in (True, 1.0):
                with self.subTest(kind=kind, path=path, invalid=invalid):
                    value = documents()[kind]
                    target = value
                    for name in path[:-1]:
                        target = target[name]
                    target[path[-1]] = invalid
                    self.assert_invalid(kind, value)

    def test_envelopes_are_closed_and_every_field_is_required(self):
        for kind, value in documents().items():
            self.assert_invalid(kind, {**value, "secret": "must_not_be_echoed"})
            for key in value:
                with self.subTest(kind=kind, missing=key):
                    missing = deepcopy(value)
                    del missing[key]
                    self.assert_invalid(kind, missing)
        for kind in ("ModelOutput", "ModelStepRequest", "model.v2", None, []):
            self.assert_invalid(kind, documents()["ModelAttemptRequest"])
        self.assert_invalid("ModelAttemptRequest", documents()["ModelAttemptRequest"],
                            request=documents()["ModelAttemptRequest"])

    def test_original_step_hash_exposure_and_epoch_must_agree(self):
        for path in (("execution_epoch",), ("step", "input_hash"), ("step", "tool_exposure_digest")):
            value = documents()["ModelAttemptRequest"]
            target = value
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = 2 if path[-1] == "execution_epoch" else "f" * 64
            with self.subTest(path=path):
                self.assert_invalid("ModelAttemptRequest", value)

    def test_result_original_context_profile_tool_scope_and_attempt_are_bound(self):
        request, result = (documents()[key] for key in ("ModelAttemptRequest", "ModelAttemptResult"))
        for path, replacement in (
            (("context", "workspace_id"), "other_workspace"),
            (("context", "based_input_seq"), 1),
            (("context", "context_revision"), 1),
            (("model_profile", "model_id"), "other_model"),
            (("model_profile", "adapter_version"), "other_adapter"),
            (("tool_catalog", "catalog_id"), "other_catalog"),
            (("tool_exposure_ref", "artifact_id"), "other_exposure"),
            (("role",), "reporter"),
            (("model_step_id",), "other_step"),
            (("attempt_id",), "other_attempt"),
            (("attempt_no",), 102),
            (("execution_epoch",), 2),
        ):
            altered = deepcopy(result)
            target = altered
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = replacement
            with self.subTest(path=path):
                self.assert_invalid("ModelAttemptResult", altered, request=request)

    def test_continuation_original_scope_and_usage_are_checked_without_request(self):
        for path, replacement in (
            (("context", "execution_epoch"), 2),
            (("tool_exposure_digest",), "f" * 64),
            (("continuation_ref", "source_run_id"), "other_run"),
            (("continuation_ref", "source_model_step_id"), "other_step"),
            (("continuation_ref", "source_attempt_id"), "other_attempt"),
            (("continuation_ref", "model_profile", "config_version"), 2),
            (("continuation_ref", "tool_catalog", "version"), 2),
            (("continuation_ref", "tool_exposure_digest"), "f" * 64),
            (("continuation_ref", "tool_exposure_ref", "artifact_id"), "other_exposure"),
            (("continuation_ref", "role"), "planner"),
            (("usage", "cached_input_tokens"), 1000000),
        ):
            result = documents()["ModelAttemptResult"]
            target = result
            for key in path[:-1]:
                target = target[key]
            target[path[-1]] = replacement
            with self.subTest(path=path):
                self.assert_invalid("ModelAttemptResult", result)

    def test_internally_valid_foreign_result_cannot_bind_original_request(self):
        original = documents()["ModelAttemptRequest"]
        for field, replacement in (
            ("model_step_id", "other_step"), ("role", "planner"),
            ("context", {**original["step"]["context"], "run_id": "other_run"}),
            ("model_profile", {**original["step"]["model_profile"], "model_id": "other_model"}),
            ("tool_catalog", {**original["step"]["tool_catalog"], "catalog_id": "other_catalog"}),
            ("tool_exposure_ref", {**original["step"]["tool_exposure_ref"], "artifact_id": "other_exposure"}),
        ):
            foreign = deepcopy(original)
            foreign["step"][field] = replacement
            result = documents()["ModelAttemptResult"]
            result[field] = deepcopy(replacement)
            result["finish_reason"] = "stop"
            continuation = result["continuation_ref"]
            if field == "model_step_id":
                continuation["source_model_step_id"] = replacement
            elif field == "context":
                continuation["source_run_id"] = replacement["run_id"]
            else:
                continuation[field] = deepcopy(replacement)
            with self.subTest(field=field):
                validate_attempt_result(result, request=foreign)
                self.assert_invalid("ModelAttemptResult", result, request=original)

    def test_partial_cancel_unknown_and_failed_usage_do_not_forge_completion(self):
        values = documents()
        request, original = values["ModelAttemptRequest"], values["ModelAttemptResult"]
        for status, reason, code in (
            ("failed", "length", "MODEL_RESPONSE_INCOMPLETE"),
            ("failed", "error", "MODEL_RATE_LIMITED"),
            ("cancelled", "cancelled", "MODEL_CANCELLED"),
            ("unknown", "unknown", "MODEL_CLOSE_UNVERIFIED"),
        ):
            result = {**deepcopy(original), "status": status, "finish_reason": reason, "error_code": code,
                      "response_complete": False, "continuation_ref": None}
            with self.subTest(status=status, reason=reason):
                validate_attempt_result(result, request=request)
                self.assertEqual(result["usage"], original["usage"])
                self.assert_invalid("ModelAttemptResult", {**result, "continuation_ref": original["continuation_ref"]})
                self.assert_invalid("ModelAttemptResult", {**result, "error_code": None})
                if status == "cancelled":
                    self.assert_invalid("ModelAttemptResult", {**result, "finish_reason": "error"})
                else:
                    self.assert_invalid("ModelAttemptResult", {**result, "response_complete": True})
        for change in ({"response_ref": None}, {"continuation_ref": None}, {"response_complete": False},
                       {"finish_reason": "length"}, {"error_code": "MODEL_FAILED"}):
            self.assert_invalid("ModelAttemptResult", {**original, **change})

    def test_request_hash_keeps_real_attempt_and_new_protocol(self):
        request = documents()["ModelAttemptRequest"]
        before = deepcopy(request)
        encoded = encode_attempt_document("ModelAttemptRequest", request)
        digest = sha256(encoded).hexdigest()
        self.assertNotEqual(digest, sha256(canonical({**request, "attempt_no": 1})).hexdigest())
        self.assertNotEqual(digest, sha256(canonical({**request, "contract_version": "model.v2"})).hexdigest())
        self.assertEqual(request, before)
        # Retry advice already binds an opaque full-request hash, with no attempt cap.
        advice = {"schema_version": 1, "codec": "devflow.model-retry.v1", "request_sha256": digest,
                  "run_id": request["step"]["context"]["run_id"], "model_step_id": request["step"]["model_step_id"],
                  "attempt_id": request["attempt_id"], "request_id": request["request_id"],
                  "execution_epoch": request["execution_epoch"], "model_profile": request["step"]["model_profile"],
                  "error_code": "MODEL_RATE_LIMITED", "status_code": 429,
                  "received_at": "2026-12-07T00:00:00Z", "delay_seconds": 60}
        validate("https://schemas.devflow.invalid/model-retry/v1/retry.schema.json", advice)

    def test_strict_decoding_limits_and_fixed_errors(self):
        request = documents()["ModelAttemptRequest"]
        encoded = encode_attempt_document("ModelAttemptRequest", request)
        for invalid in (
            b"", b"null", b"[]", b"{", b"\xff", b'{"secret":"must_not_be_echoed","secret":"again"}',
            b'{"attempt_no":NaN}', encoded.replace(b'"attempt_no":101', b'"attempt_no":101.0'),
            encoded.replace(b'"attempt_no":101', b'"attempt_no":1.01e2'),
            encoded.replace(b'"attempt_no":101', b'"attempt_no":101,"attempt_no":101'),
            b'{"credential_ref":"\\ud800"}', b"[" * 66 + b"0" + b"]" * 66,
            b" " * (MAX_DOCUMENT_BYTES + 1), encoded.decode(), bytearray(encoded),
        ):
            with self.subTest(kind=type(invalid), length=len(invalid)):
                with self.assertRaises(ContractError) as raised:
                    decode_attempt_document("ModelAttemptRequest", invalid)
                self.assertEqual(raised.exception.code, "MODEL_ATTEMPT_DOCUMENT_INVALID")
                self.assertNotIn("must_not_be_echoed", str(raised.exception))
        # The envelope has fixed field sizes; test its byte guard independently.
        with patch("contracts.model_attempt_v1.MAX_DOCUMENT_BYTES", len(encoded)):
            self.assertEqual(encode_attempt_document("ModelAttemptRequest", request), encoded)
        with patch("contracts.model_attempt_v1.MAX_DOCUMENT_BYTES", len(encoded) - 1):
            self.assert_invalid("ModelAttemptRequest", request)

    def test_schema_reuses_exact_original_step_and_result_conditionals(self):
        schema = read_json(ROOT / "schemas/model-attempt-v1/attempt.schema.json")
        old = read_json(ROOT / "schemas/model-v2/model.schema.json")
        self.assertEqual(schema["$id"], SCHEMA_URI)
        for kind in KINDS:
            current, previous = schema["$defs"][kind], old["$defs"][kind]
            self.assertEqual(current["required"], previous["required"])
            self.assertEqual(set(current["properties"]), set(previous["properties"]))
            for name, reference in current["properties"].items():
                if name in {"contract_version", "attempt_no"}:
                    continue
                expected = (f"{MODEL_SCHEMA}#/$defs/ModelStepRequest" if name == "step"
                            else f"{MODEL_SCHEMA}#/$defs/{kind}/properties/{name}")
                self.assertEqual(reference, {"$ref": expected})
        self.assertEqual(schema["$defs"]["ModelAttemptResult"]["allOf"],
                         [{"$ref": f"{MODEL_SCHEMA}#/$defs/ModelAttemptResult/allOf/{index}"}
                          for index in range(len(old["$defs"]["ModelAttemptResult"]["allOf"]))])


class AttemptMetadataReuseTests(unittest.TestCase):
    def setUp(self):
        attempts._validated_metadata.cache_clear()
        self.addCleanup(attempts._validated_metadata.cache_clear)
        self.values = documents()

    def test_successful_metadata_reuse_does_not_retain_mutable_values(self):
        for expected_size, (kind, value) in enumerate(self.values.items(), 1):
            with self.subTest(kind=kind):
                with patch.object(attempts, "validate", wraps=attempts.validate) as validate_shape:
                    encoded = encode_attempt_document(kind, value)
                    decoded = decode_attempt_document(kind, encoded)
                    decoded["attempt_no"] += 1
                    self.assertEqual(decode_attempt_document(kind, encoded), value)
                    self.assertEqual(encode_attempt_document(kind, value), encoded)
                    self.assertEqual(validate_shape.call_count, 1)
                value["unexpected"] = "secret_must_not_escape"
                for _ in range(2):
                    with self.assertRaises(ContractError) as raised:
                        encode_attempt_document(kind, value)
                    self.assertEqual(str(raised.exception), "Invalid model attempt document")
                self.assertEqual(attempts._validated_metadata.cache_info().currsize, expected_size)

    def test_warm_metadata_does_not_normalize_invalid_python_types(self):
        class Integer(int):
            pass

        class String(str):
            pass

        class Object(dict):
            pass

        original = self.values["ModelAttemptRequest"]
        encode_attempt_document("ModelAttemptRequest", original)
        invalid_values = [Object(original)]
        for key, replacement in (("attempt_no", Integer(original["attempt_no"])),
                                 ("attempt_no", float(original["attempt_no"])),
                                 ("attempt_id", String(original["attempt_id"])),
                                 ("step", Object(original["step"]))):
            invalid_values.append({**original, key: replacement})
        for value in invalid_values:
            with self.subTest(value_type=type(value)):
                with self.assertRaises(ContractError):
                    encode_attempt_document("ModelAttemptRequest", value)
        self.assertEqual(attempts._validated_metadata.cache_info().currsize, 1)

    def test_result_binding_is_rechecked_for_independently_valid_cached_requests(self):
        original, foreign = self.values, documents(102)
        for values in (original, foreign):
            validate_attempt_result(values["ModelAttemptResult"], request=values["ModelAttemptRequest"])
        for result, request in ((original["ModelAttemptResult"], foreign["ModelAttemptRequest"]),
                                (foreign["ModelAttemptResult"], original["ModelAttemptRequest"])):
            with self.assertRaises(ContractError):
                validate_attempt_result(result, request=request)
        with self.assertRaises(ContractError):
            encode_attempt_document("ModelAttemptResult", original["ModelAttemptRequest"])
        old_protocol = {**original["ModelAttemptRequest"], "contract_version": "model.v2"}
        with self.assertRaises(ContractError):
            validate_attempt_request(old_protocol)

    def test_size_limits_apply_after_a_hit_and_large_metadata_is_not_retained(self):
        kind = "ModelAttemptRequest"
        value = self.values[kind]
        encoded = encode_attempt_document(kind, value)
        with patch.object(attempts, "MAX_DOCUMENT_BYTES", len(encoded) - 1):
            with self.assertRaises(ContractError):
                encode_attempt_document(kind, value)
        attempts._validated_metadata.cache_clear()
        with patch.object(attempts, "_MAX_CACHED_BYTES", len(encoded) - 1):
            with patch.object(attempts, "validate", wraps=attempts.validate) as validate_shape:
                self.assertEqual(encode_attempt_document(kind, value), encoded)
                self.assertEqual(encode_attempt_document(kind, value), encoded)
                self.assertEqual(validate_shape.call_count, 2)
        self.assertEqual(attempts._validated_metadata.cache_info().currsize, 0)

    def test_metadata_eviction_revalidates_original_bytes(self):
        original = self.values["ModelAttemptRequest"]
        for index in range(129):
            encode_attempt_document("ModelAttemptRequest", {**original, "request_id": f"request_{index}"})
        self.assertEqual(attempts._validated_metadata.cache_info().currsize, 128)
        with patch.object(attempts, "validate", wraps=attempts.validate) as validate_shape:
            encode_attempt_document("ModelAttemptRequest", {**original, "request_id": "request_0"})
            self.assertEqual(validate_shape.call_count, 1)


if __name__ == "__main__":
    unittest.main()
