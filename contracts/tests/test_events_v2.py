"""Durable event v2 metadata and explicit version boundary tests."""

from copy import deepcopy
import unittest

from contracts.events import validate_event, validate_sse_event
from contracts.tests.test_events_questions import FIXTURES, event
from contracts.tests.test_api_v2 import MODEL, PROVENANCE
from contracts.validation import ContractError, ROOT, read_json


def event_v2(name):
    if name == "message.usage_changed":
        value = event("message.finalized")
        value["type"] = name
        value["payload"] = {"message_id": "message_demo", "message_version": 3, "status": "final", **PROVENANCE, "usage_class": "superseded", "superseded_reason": "new_input"}
    else:
        value = event(name)
    value["schema_version"] = 2
    payload = value["payload"]
    if name == "run.created":
        payload.update(MODEL)
    if name in {"message.delta", "message.finalized"}:
        payload.update(PROVENANCE)
    if name == "run.finished":
        payload.setdefault("result_message_id", "message_result")
    return value


class EventV2Tests(unittest.TestCase):
    def test_every_event_has_valid_v2_frame_and_v1_remains_unchanged(self):
        names = set(FIXTURES["event_payloads"]) | {"message.usage_changed"}
        schema = read_json(ROOT / "schemas" / "v2" / "events.schema.json")
        self.assertEqual(names, {variant["properties"]["type"]["const"] for variant in schema["oneOf"]})
        for name in names:
            with self.subTest(name=name):
                value = event_v2(name)
                validate_event(value, version=2)
                validate_sse_event(f"{value['run_id']}:{value['seq']}", name, value, version=2)
                with self.assertRaises(ContractError):
                    validate_event(value)
        validate_event(event("run.created"))
        with self.assertRaises(ContractError):
            validate_event(event("run.created"), version=2)

    def test_usage_change_preserves_text_and_requires_reason_and_source_pair(self):
        value = event_v2("message.usage_changed")
        for changes in ({"superseded_reason": None}, {"source_attempt_id": None}, {"usage_class": "process"}, {"text": "replacement"}, {"content": "replacement"}):
            bad = deepcopy(value)
            bad["payload"].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ContractError):
                validate_event(bad, version=2)
        delta = event_v2("message.delta")
        delta["payload"].update(usage_class="superseded", superseded_reason="new_input")
        validate_event(delta, version=2)

    def test_terminal_failure_and_cancellation_also_reference_formal_result(self):
        for status in ("succeeded", "failed", "cancelled"):
            value = event_v2("run.finished")
            value["payload"]["status"] = status
            validate_event(value, version=2)
            del value["payload"]["result_message_id"]
            with self.subTest(status=status), self.assertRaises(ContractError):
                validate_event(value, version=2)

    def test_profile_pair_and_provenance_fields_cannot_be_omitted(self):
        value = event_v2("run.created")
        value["payload"]["api_profile"] = "deepseek.chat-completions.v1"
        with self.assertRaises(ContractError):
            validate_event(value, version=2)
        for name in ("message.delta", "message.finalized"):
            for missing in PROVENANCE:
                value = event_v2(name)
                del value["payload"][missing]
                with self.subTest(name=name, missing=missing), self.assertRaises(ContractError):
                    validate_event(value, version=2)

    def test_raw_continuation_is_not_a_public_event_field(self):
        for name in ("message.delta", "message.finalized", "model.attempt_completed", "message.usage_changed"):
            for field in ("continuation_ref", "reasoning_content", "output_items"):
                value = event_v2(name)
                value["payload"][field] = "private-value"
                with self.subTest(name=name, field=field), self.assertRaises(ContractError) as raised:
                    validate_event(value, version=2)
                self.assertNotIn("private-value", str(raised.exception))

    def test_existing_semantic_guards_and_sse_identity_remain_active(self):
        value = event_v2("message.delta")
        value["payload"]["end_offset"] += 1
        with self.assertRaises(ContractError):
            validate_event(value, version=2)
        value = event_v2("run.created")
        with self.assertRaises(ContractError):
            validate_sse_event("other_run:1", value["type"], value, version=2)
        for version in (True, False, "2", 3):
            with self.subTest(version=version), self.assertRaises(ContractError):
                validate_event(value, version=version)


if __name__ == "__main__":
    unittest.main()
