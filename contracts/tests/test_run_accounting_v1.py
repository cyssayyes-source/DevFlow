"""Truthful loop accounting is not a legacy budget or a grant to run."""

from copy import deepcopy
import json
import unittest

from contracts.run_accounting_v1 import MAX_DOCUMENT_BYTES, decode_accounting, encode_accounting
from contracts.validation import ContractError, validate


def accounting():
    return {"contract_version": "run-accounting.v1", "run_id": "original", "limits_ref": "a" * 64,
            "limits": {"mode": "loop_only.v1", "max_loops": 3},
            "consumed": {"logical_steps": 2, "model_attempts": 101, "tokens": 123,
                         "graph_steps": 900, "active_seconds": 3600.125},
            "reserved": {"tokens": 400, "active_seconds": 5.25}, "measurement_quality": "unknown"}


class RunAccountingContractTests(unittest.TestCase):
    def test_round_trip_preserves_facts_without_attempt_time_or_token_budget(self):
        value = accounting()
        original = deepcopy(value)
        encoded = encode_accounting(value)
        self.assertEqual(decode_accounting(encoded), original)
        self.assertEqual(value, original)
        self.assertEqual(encode_accounting(decode_accounting(encoded)), encoded)
        self.assertLess(len(encoded), MAX_DOCUMENT_BYTES)
        for quality in ("measured", "estimated", "unknown"):
            value["measurement_quality"] = quality
            self.assertEqual(decode_accounting(encode_accounting(value)), value)

    def test_zero_and_safe_integer_boundaries_are_exact(self):
        value = accounting()
        for maximum in (1, 9007199254740991):
            value["limits"]["max_loops"] = maximum
            value["consumed"].update(logical_steps=maximum, model_attempts=9007199254740991,
                                     tokens=9007199254740991, graph_steps=9007199254740991)
            self.assertEqual(decode_accounting(encode_accounting(value)), value)
        value["consumed"] = dict.fromkeys(value["consumed"], 0)
        value["reserved"] = dict.fromkeys(value["reserved"], 0)
        encode_accounting(value)

    def test_counters_do_not_coerce_bool_float_string_or_unsafe_integer(self):
        paths = [("limits", "max_loops"), ("reserved", "tokens")]
        paths += [("consumed", key) for key in ("logical_steps", "model_attempts", "tokens", "graph_steps")]
        for parent, key in paths:
            for invalid in (True, False, 1.0, "1", -1, None, 9007199254740992):
                value = accounting()
                value[parent][key] = invalid
                with self.subTest(parent=parent, key=key, invalid=invalid), self.assertRaises(ContractError):
                    encode_accounting(value)
        for value in (0, -1):
            document = accounting()
            document["limits"]["max_loops"] = value
            with self.assertRaises(ContractError):
                encode_accounting(document)

    def test_seconds_allow_fractions_but_not_nonfinite_or_negative_values(self):
        for parent in ("consumed", "reserved"):
            for invalid in (True, -0.01, float("inf"), float("-inf"), float("nan"), "1", None, 9007199254740992):
                value = accounting()
                value[parent]["active_seconds"] = invalid
                with self.subTest(parent=parent, invalid=invalid), self.assertRaises(ContractError):
                    encode_accounting(value)

    def test_limit_identity_and_closed_shapes_are_enforced(self):
        invalid = [accounting() | {"deadline_at": None}, accounting() | {"version": 1},
                   accounting() | {"budget": {}}, accounting() | {"limits_ref": "b"},
                   accounting() | {"run_id": ""}, accounting() | {"contract_version": "model.v2"}]
        for parent, addition in (("limits", {"max_attempts_per_step": 100}),
                                 ("limits", {"mode": "budget.v1"}),
                                 ("consumed", {"logical_steps": 4}),
                                 ("reserved", {"logical_steps": 0})):
            value = accounting()
            value[parent].update(addition)
            invalid.append(value)
        for key in accounting():
            invalid.append({name: value for name, value in accounting().items() if name != key})
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ContractError):
                encode_accounting(value)

    def test_strict_decode_rejects_duplicate_members_invalid_utf8_and_oversize(self):
        valid = encode_accounting(accounting())
        for content in (b"", bytearray(valid), b"\xff", b"[]", b"NaN",
                        valid[:-1] + b',"run_id":"original"}',
                        b" " * (MAX_DOCUMENT_BYTES + 1)):
            with self.subTest(kind=type(content)), self.assertRaises(ContractError) as raised:
                decode_accounting(content)
            self.assertEqual(raised.exception.code, "RUN_ACCOUNTING_DOCUMENT_INVALID")

    def test_legacy_budget_cannot_be_relabeled_or_accept_new_projection(self):
        with self.assertRaises(ContractError):
            validate("api.schema.json", accounting(), "Budget", version=2)
        old = {"version": 1, "limits": {"max_model_attempts": 10, "max_attempts_per_step": 2,
               "max_total_tokens": 10000, "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
               "deadline_seconds": 600, "max_graph_steps": 30},
               "consumed": {"model_attempts": 0, "tokens": 0, "graph_steps": 0, "active_seconds": 0},
               "reserved": {"model_attempts": 0, "tokens": 0, "graph_steps": 0, "active_seconds": 0},
               "deadline_at": "2026-12-08T00:10:00Z", "measurement_quality": "measured"}
        validate("api.schema.json", old, "Budget", version=2)
        with self.assertRaises(ContractError):
            decode_accounting(json.dumps(old).encode())
