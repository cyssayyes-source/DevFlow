"""New event semantics cannot enter the frozen legacy append boundary."""

from copy import deepcopy
import unittest

from contracts.accounting_events_v1 import (
    MAX_EVENT_BYTES, decode_accounting_event, encode_accounting_event, validate_accounting_append,
)
from contracts.events import validate_event
from contracts.modules_v2 import validate_module_request
from contracts.tests.test_run_accounting_v1 import accounting
from contracts.validation import ContractError


def event(seq=1):
    return {"schema_version": 3, "type": "accounting.updated", "run_id": "original", "seq": seq,
            "run_version": 2, "occurred_at": "2026-12-08T00:00:00Z", "payload": accounting()}


def append():
    return {"transaction_id": "original_transaction", "run_id": "original",
            "expected_run_version": 1, "events": [event(1), event(2)]}


class AccountingEventTests(unittest.TestCase):
    def test_roundtrip_and_contiguous_batch_preserve_original_documents(self):
        request = append()
        original = deepcopy(request)
        validate_accounting_append(request)
        for item in request["events"]:
            self.assertEqual(decode_accounting_event(encode_accounting_event(item)), item)
        self.assertEqual(request, original)
        request["expected_run_version"] = 2
        validate_accounting_append(request)

    def test_event_identity_exact_counters_and_new_type_are_required(self):
        invalid = [event() | {"type": "budget.updated"}, event() | {"schema_version": 2},
                   event() | {"run_id": "foreign"}, event() | {"extra": True}]
        for field in ("schema_version", "seq", "run_version"):
            for value in (True, 1.0, 0, -1, 9007199254740992):
                invalid.append(event() | {field: value})
        item = event()
        item["payload"]["consumed"]["logical_steps"] = 4
        invalid.append(item)
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ContractError) as raised:
                encode_accounting_event(item)
            self.assertEqual(raised.exception.code, "ACCOUNTING_EVENT_INVALID")

    def test_batch_cannot_mix_runs_versions_gaps_or_missing_transaction(self):
        cases = [append() | {"events": []}, append() | {"events": [event()] * 101},
                 append() | {"run_id": "other"}, append() | {"expected_run_version": 3},
                 append() | {"expected_run_version": True}, append() | {"expected_run_version": 1.0},
                 append() | {"transaction_id": ""}, append() | {"extra": True}]
        for change in ({"seq": 3}, {"seq": 1}, {"run_version": 1}):
            item = append()
            item["events"][1].update(change)
            cases.append(item)
        for item in cases:
            with self.subTest(item=item), self.assertRaises(ContractError):
                validate_accounting_append(item)

    def test_legacy_validator_still_rejects_new_event_and_new_append_rejects_old(self):
        with self.assertRaises(ContractError):
            validate_event(event(), version=2)
        with self.assertRaises(ContractError):
            validate_module_request("storage.append_events", append())
        old = event() | {"schema_version": 2, "type": "run.created"}
        old["payload"] = {"session_id": "session", "workspace_id": "workspace", "status": "queued",
                          "execution_mode": "controlled_local", "provider_id": "openai", "model_id": "original",
                          "api_profile": "openai.responses.v1"}
        validate_event(old, version=2)
        with self.assertRaises(ContractError):
            validate_accounting_append(append() | {"events": [old]})

    def test_decode_is_bounded_strict_and_errors_do_not_echo_payload(self):
        encoded = encode_accounting_event(event())
        for content in (b"", bytearray(encoded), b"\xff", b"[]", b" " * (MAX_EVENT_BYTES + 1),
                        encoded[:-1] + b',"type":"sensitive-marker"}'):
            with self.subTest(kind=type(content)), self.assertRaises(ContractError) as raised:
                decode_accounting_event(content)
            self.assertNotIn("sensitive-marker", str(raised.exception))
