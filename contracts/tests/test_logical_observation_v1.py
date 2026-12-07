"""Logical observation keeps old facts and explicit, unfiltered event versions."""

from copy import deepcopy
import unittest

from contracts.api import validate_http_response
from contracts.events import validate_event
from contracts.logical_observation_v1 import (
    CONTRACT_VERSION, MAX_EVENT_BYTES, MAX_SNAPSHOT_BYTES, decode_event, decode_snapshot,
    encode_event, encode_snapshot, validate_sse_event,
)
from contracts.tests.test_accounting_events_v1 import event
from contracts.tests.test_api_v2 import examples_v2
from contracts.tests.test_run_accounting_v1 import accounting
from contracts.validation import ContractError


def snapshot():
    value = examples_v2()["getRun"]["response"]
    value.pop("budget")
    return value | {"contract_version": CONTRACT_VERSION,
                    "accounting": accounting() | {"run_id": value["run"]["id"]}}


class LogicalObservationContractTests(unittest.TestCase):
    def test_snapshot_preserves_original_facts_and_accounting_without_legacy_budget(self):
        value = snapshot()
        original = deepcopy(value)
        self.assertEqual(decode_snapshot(encode_snapshot(value)), original)
        self.assertEqual(value, original)
        with self.assertRaises(ContractError):
            validate_http_response("getRun", 200, value, version=2)
        validate_http_response("getRun", 200, examples_v2()["getRun"]["response"], version=2)
        cases = [examples_v2()["getRun"]["response"], value | {"budget": {}},
                 value | {"accounting": accounting() | {"run_id": "foreign"}}]
        for field in ("context_revision", "based_input_seq"):
            changed = deepcopy(value)
            changed["messages"]["items"][0][field] = 100
            cases.append(changed)
        changed = deepcopy(value)
        changed["accounting"]["consumed"]["logical_steps"] = 4
        cases.append(changed)
        changed = deepcopy(value)
        changed["question"]["run_id"] = "foreign"
        cases.append(changed)
        for changed in cases:
            with self.subTest(changed=changed), self.assertRaises(ContractError):
                encode_snapshot(changed)

    def test_original_lifecycle_and_accounting_envelopes_keep_exact_sse_identity(self):
        lifecycle = {"schema_version": 2, "run_id": "original", "seq": 1, "run_version": 2,
            "occurred_at": "2026-12-08T00:00:00Z", "type": "run.status_changed",
            "payload": {"from": "queued", "to": "running"}}
        for item in (lifecycle, event(2)):
            self.assertEqual(decode_event(encode_event(item)), item)
            validate_sse_event(f"original:{item['seq']}", item["type"], item)
            for identifier, kind in (("original:99", item["type"]), (f"original:{item['seq']}", "other")):
                with self.assertRaises(ContractError):
                    validate_sse_event(identifier, kind, item)
        validate_event(lifecycle, version=2)
        with self.assertRaises(ContractError):
            validate_event(event(), version=2)
        bad_transition = deepcopy(lifecycle)
        bad_transition["payload"]["to"] = "succeeded"
        cases = [bad_transition, event() | {"schema_version": 2}, event() | {"schema_version": 3.0},
                 event() | {"type": "budget.updated"}, lifecycle | {"type": "unknown"},
                 lifecycle | {"schema_version": 2.0}, lifecycle | {"run_version": True}]
        for item in cases:
            with self.subTest(item=item), self.assertRaises(ContractError):
                encode_event(item)

    def test_bounded_strict_decoders_refuse_duplicate_keys_and_invalid_bytes(self):
        for encode, decode, value, maximum in ((encode_snapshot, decode_snapshot, snapshot(), MAX_SNAPSHOT_BYTES),
                                               (encode_event, decode_event, event(), MAX_EVENT_BYTES)):
            content = encode(value)
            for bad in (b"", b"[]", b"NaN", b"\xff", bytearray(content),
                        content[:-1] + b',"run":null,"run":null}', b" " * (maximum + 1)):
                with self.subTest(decoder=decode.__name__, kind=type(bad)), self.assertRaises(ContractError):
                    decode(bad)
