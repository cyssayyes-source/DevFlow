import copy
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from contracts.events import validate_cursor, validate_event, validate_sse_event
from contracts.questions import validate_answer, validate_question, validate_question_publishability, validate_response_schema
from contracts.validation import ContractError, validate


FIXTURES = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "events-questions.json").read_text(encoding="utf-8"))


def event(name):
    return {**copy.deepcopy(FIXTURES["envelope"]), "type": name, "payload": copy.deepcopy(FIXTURES["event_payloads"][name])}


class QuestionContractTests(unittest.TestCase):
    def setUp(self):
        self.question = copy.deepcopy(FIXTURES["question"])
        self.answer = copy.deepcopy(FIXTURES["answer"])

    def test_published_question_and_answer(self):
        validate_question(self.question)
        validate_answer(self.question, self.answer, "waiting_input")

    def test_supported_fields_and_actual_answer_values(self):
        self.question["response_schema"] = {
            "type": "object", "additionalProperties": False,
            "required": ["note", "targets", "enabled", "count"],
            "properties": {
                "note": {"type": "string", "title": "Note", "minLength": 1, "maxLength": 16},
                "targets": {"type": "array", "title": "Targets", "items": {"type": "string", "enum": ["api", "cli"]}, "maxItems": 2, "minItems": 1, "uniqueItems": True},
                "enabled": {"type": "boolean", "title": "Enabled"},
                "count": {"type": "integer", "title": "Count", "minimum": 1, "maximum": 10},
            },
        }
        self.answer["values"] = {"note": "keep behavior", "targets": ["api", "cli"], "enabled": False, "count": 2}
        validate_answer(self.question, self.answer, "waiting_input")
        for key, value in (("note", ""), ("targets", ["api", "api"]), ("enabled", "true"), ("count", 1.5), ("count", True)):
            with self.subTest(key=key, value=value):
                command = copy.deepcopy(self.answer)
                command["values"][key] = value
                with self.assertRaises(ValueError):
                    validate_answer(self.question, command, "waiting_input")

    def test_model_cannot_extend_schema_dialect(self):
        for keyword, value in (("$ref", "https://example.com/schema.json"), ("pattern", ".*"), ("default", "approve"), ("script", "alert(1)")):
            with self.subTest(keyword=keyword):
                schema = copy.deepcopy(self.question["response_schema"])
                schema["properties"]["target_behavior"][keyword] = value
                with self.assertRaises(ValueError):
                    validate_response_schema(schema)
        schema = copy.deepcopy(self.question["response_schema"])
        schema["properties"]["nested"] = {"type": "object", "properties": {}}
        with self.assertRaises(ValueError):
            validate_response_schema(schema)

    def test_required_field_and_range_invariants(self):
        schema = copy.deepcopy(self.question["response_schema"])
        schema["required"].append("missing")
        with self.assertRaises(ValueError):
            validate_response_schema(schema)
        schema["required"] = []
        schema["properties"] = {"text": {"type": "string", "title": "Text", "minLength": 10, "maxLength": 5}}
        with self.assertRaises(ValueError):
            validate_response_schema(schema)

    def test_publication_rejects_empty_integer_domains_but_preserves_history(self):
        self.question["response_schema"] = {
            "type": "object", "additionalProperties": False, "required": ["count"],
            "properties": {"count": {"type": "integer", "title": "Count", "minimum": 0.1, "maximum": 0.9}},
        }
        for allow_skip in (False, True):
            self.question["allow_skip"] = allow_skip
            validate_question(self.question)
            with self.assertRaises(ContractError) as error:
                validate_question_publishability(self.question)
            self.assertEqual(error.exception.code, "QUESTION_UNANSWERABLE")
        validate_answer(self.question, {
            "question_revision": self.question["question_revision"],
            "expected_question_version": self.question["version"], "disposition": "skipped",
        }, "waiting_input")
        self.question["status"] = "withdrawn"
        self.question["withdrawal_reason"] = "Invalid generated question"
        validate_question(self.question)

    def test_publication_accepts_single_integer_and_fractional_number_answers(self):
        for kind, lower, upper, answer in (
            ("integer", 0.1, 1.0, 1), ("integer", -1.0, -0.1, -1),
            ("number", 0.1, 0.9, 0.5), ("number", -0.9, -0.1, -0.5),
            ("number", 0.1, 0.1, 0.1),
        ):
            with self.subTest(kind=kind, minimum=lower, maximum=upper):
                self.question["response_schema"] = {
                    "type": "object", "additionalProperties": False, "required": ["count"],
                    "properties": {"count": {"type": kind, "title": "Count", "minimum": lower, "maximum": upper}},
                }
                validate_question_publishability(self.question)
                self.answer["values"] = {"count": answer}
                validate_answer(self.question, self.answer, "waiting_input")

    def test_publication_counts_required_values_and_command_envelope(self):
        names = [f"f{i}" for i in range(8)]
        for target_size in (65536, 65537):
            values = {name: "" for name in names}
            command = {
                "question_revision": self.question["question_revision"],
                "expected_question_version": 9007199254740991,
                "disposition": "submitted", "values": values,
            }
            remaining = target_size - len(json.dumps(command, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            for name in names:
                length = min(8192, remaining)
                values[name] = "a" * length
                remaining -= length
            self.assertEqual(remaining, 0)
            self.assertEqual(len(json.dumps(command, ensure_ascii=False, separators=(",", ":")).encode("utf-8")), target_size)
            self.question["response_schema"] = {
                "type": "object", "additionalProperties": False, "required": names,
                "properties": {name: {"type": "string", "title": name, "minLength": len(value), "maxLength": 8192} for name, value in values.items()},
            }
            if target_size == 65536:
                validate_question_publishability(self.question)
                validate_answer({**self.question, "version": 9007199254740991}, command, "waiting_input")
            else:
                with self.assertRaises(ContractError) as error:
                    validate_question_publishability(self.question)
                self.assertEqual(error.exception.code, "QUESTION_ANSWER_TOO_LARGE")

    def test_publication_counts_choice_utf8_and_json_escaping(self):
        names = [f"f{i}" for i in range(16)]
        for choice in ("\u4e2d" * 256, "\n" * 256):
            self.question["response_schema"] = {
                "type": "object", "additionalProperties": False, "required": names,
                "properties": {
                    name: {
                        "type": "array", "title": name, "minItems": 32, "maxItems": 32,
                        "uniqueItems": True, "items": {"type": "string", "enum": [choice[:-2] + str(i) for i in range(32)]},
                    } for name in names
                },
            }
            validate_question(self.question)
            with self.assertRaises(ContractError) as error:
                validate_question_publishability(self.question)
            self.assertEqual(error.exception.code, "QUESTION_ANSWER_TOO_LARGE")

    def test_publication_uses_optional_omission_and_available_short_choices(self):
        fields = {
            "note": {"type": "string", "title": "Note", "minLength": 8192, "maxLength": 8192},
            "choice": {"type": "string", "title": "Choice", "enum": ["long" * 64, "x"]},
            "many": {"type": "array", "title": "Many", "minItems": 2, "maxItems": 3, "uniqueItems": True, "items": {"type": "string", "enum": ["long" * 64, "x", "y"]}},
            "enabled": {"type": "boolean", "title": "Enabled"},
        }
        self.question["response_schema"] = {
            "type": "object", "additionalProperties": False, "required": ["choice", "many", "enabled"], "properties": fields,
        }
        original = copy.deepcopy(self.question)
        validate_question_publishability(self.question)
        self.assertEqual(self.question, original)
        self.answer["values"] = {"choice": "x", "many": ["x", "y"], "enabled": True}
        validate_answer(self.question, self.answer, "waiting_input")

    def test_unknown_answers_and_missing_required_rejected(self):
        for values in ({}, {"target_behavior": "something_else"}, {"target_behavior": "preserve_compatibility", "approve": True}):
            with self.subTest(values=values):
                self.answer["values"] = values
                with self.assertRaises(ValueError):
                    validate_answer(self.question, self.answer, "waiting_input")

    def test_skip_requires_permission_and_omits_values(self):
        command = {"question_revision": 1, "expected_question_version": 2, "disposition": "skipped"}
        with self.assertRaisesRegex(ValueError, "QUESTION_SKIP_NOT_ALLOWED"):
            validate_answer(self.question, command, "waiting_input")
        self.question["allow_skip"] = True
        validate_answer(self.question, command, "waiting_input")
        command["values"] = {}
        with self.assertRaises(ValueError):
            validate_answer(self.question, command, "waiting_input")

    def test_stale_wait_and_resource_versions_rejected(self):
        for key in ("question_revision", "expected_question_version"):
            with self.subTest(key=key):
                command = copy.deepcopy(self.answer)
                command[key] += 1
                with self.assertRaisesRegex(ValueError, "VERSION_CONFLICT"):
                    validate_answer(self.question, command, "waiting_input")

    def test_recovery_cancel_terminal_and_nonpending_rejected(self):
        for state in ("running", "recovering", "recovery_required", "cancelling", "succeeded", "failed", "cancelled"):
            with self.subTest(state=state), self.assertRaisesRegex(ValueError, "RUN_NOT_READY"):
                validate_answer(self.question, self.answer, state)
        self.question["status"] = "preparing"
        with self.assertRaisesRegex(ValueError, "QUESTION_NOT_PENDING"):
            validate_answer(self.question, self.answer, "waiting_input")

    def test_expiry_is_bound_and_checked_at_acceptance(self):
        self.question["expires_at"] = "2026-12-05T02:00:00Z"
        with self.assertRaises(ValueError):
            validate_question(self.question)
        self.question["expiry_action"] = "replan"
        validate_answer(self.question, self.answer, "waiting_input", now=datetime(2026, 12, 5, 1, 59, tzinfo=timezone.utc))
        with self.assertRaisesRegex(ValueError, "QUESTION_NOT_PENDING"):
            validate_answer(self.question, self.answer, "waiting_input", now=datetime(2026, 12, 5, 2, tzinfo=timezone.utc))

    def test_persisted_answer_requires_input_identity(self):
        self.question["status"] = "answered"
        with self.assertRaises(ValueError):
            validate_question(self.question)
        self.question["answer_input_id"] = "input_answer"
        validate_question(self.question)

    def test_invalid_answers_have_uniform_redacted_errors(self):
        secret = "private_answer_9c57b0"
        self.answer["values"]["target_behavior"] = secret
        with self.assertRaises(ContractError) as error:
            validate_answer(self.question, self.answer, "waiting_input")
        self.assertNotIn(secret, str(error.exception))
        self.question["response_schema"]["properties"]["target_behavior"]["$ref"] = secret
        with self.assertRaises(ContractError) as error:
            validate_question(self.question)
        self.assertNotIn(secret, str(error.exception))


class EventContractTests(unittest.TestCase):
    def test_every_declared_event_has_a_valid_fixture(self):
        schema = json.loads((Path(__file__).resolve().parents[1] / "schemas" / "events.schema.json").read_text(encoding="utf-8"))
        declared = {item["properties"]["type"]["const"] for item in schema["oneOf"]}
        self.assertEqual(declared, set(FIXTURES["event_payloads"]))
        self.assertEqual(len(declared), 26)
        for name in declared:
            with self.subTest(name=name):
                validate_event(event(name))

    def test_closed_envelopes_payloads_and_supported_versions(self):
        for name in FIXTURES["event_payloads"]:
            with self.subTest(name=name):
                invalid = event(name)
                invalid["payload"]["unexpected"] = True
                with self.assertRaises(ValueError):
                    validate_event(invalid)
        for key, value in (("schema_version", 2), ("seq", 0), ("occurred_at", "2026-12-05T02:00:00"), ("type", "run.pause_unknown")):
            with self.subTest(key=key):
                invalid = event("run.created")
                invalid[key] = value
                with self.assertRaises(ValueError):
                    validate_event(invalid)

    def test_sse_identity_and_event_type_must_match_envelope(self):
        value = event("run.created")
        validate_sse_event("run_demo:18", "run.created", value)
        for event_id, event_type in (("other_run:18", "run.created"), ("run_demo:19", "run.created"), ("run_demo:18", "run.paused")):
            with self.subTest(event_id=event_id, event_type=event_type), self.assertRaises(ValueError):
                validate_sse_event(event_id, event_type, value)

    def test_unicode_code_points_not_utf16_or_bytes(self):
        value = event("message.delta")
        validate_event(value)
        for bad_offset in (1, 3, 5):
            value["payload"]["end_offset"] = bad_offset
            with self.subTest(offset=bad_offset), self.assertRaises(ValueError):
                validate_event(value)
        value = event("message.finalized")
        value["payload"]["content_offset"] = 3
        with self.assertRaises(ValueError):
            validate_event(value)

    def test_cursors_are_single_run_and_consistent(self):
        self.assertEqual(validate_cursor("run_demo"), 0)
        self.assertEqual(validate_cursor("run_demo", 0), 0)
        self.assertEqual(validate_cursor("run_demo", 18, "run_demo:18"), 18)
        for after, last in ((17, "run_demo:18"), (None, "other:18"), (None, "run_demo:018"), (None, "run_demo:0"), (-1, None), (True, None)):
            with self.subTest(after=after, last=last), self.assertRaises(ValueError):
                validate_cursor("run_demo", after, last)

    def test_preparing_questions_cannot_be_published(self):
        value = event("question.requested")
        value["payload"]["status"] = "preparing"
        with self.assertRaises(ValueError):
            validate_event(value)
        value = event("question.requested")
        value["payload"]["run_id"] = "other_run"
        with self.assertRaises(ValueError):
            validate_event(value)

    def test_answer_disposition_and_status_agree(self):
        value = event("question.answered")
        value["payload"]["disposition"] = "skipped"
        with self.assertRaises(ValueError):
            validate_event(value)
        value["payload"]["status"] = "skipped"
        validate_event(value)

    def test_input_application_advances_one_revision(self):
        value = event("input.applied")
        value["payload"]["context_revision"] = 2
        with self.assertRaises(ValueError):
            validate_event(value)
        value["payload"]["context_revision"] = 1
        value["payload"]["from_seq"] = 3
        with self.assertRaises(ValueError):
            validate_event(value)

    def test_terminal_runs_cannot_be_reopened(self):
        value = event("run.status_changed")
        value["payload"] = {"from": "succeeded", "to": "running"}
        with self.assertRaises(ValueError):
            validate_event(value)

    def test_finalized_artifact_requires_hash_and_partial_reason(self):
        value = event("message.finalized")
        del value["payload"]["content"]
        value["payload"]["content_ref"] = "artifact_message"
        with self.assertRaises(ContractError):
            validate_event(value)
        value["payload"]["content_hash"] = "a" * 64
        validate_event(value)
        value["payload"]["status"] = "partial"
        with self.assertRaises(ContractError):
            validate_event(value)
        value["payload"]["partial_reason"] = "stream_interrupted"
        validate_event(value)

    def test_semantic_errors_use_the_public_contract_error(self):
        value = event("message.delta")
        value["payload"]["end_offset"] = 100
        with self.assertRaises(ContractError):
            validate_event(value)
        with self.assertRaises(ContractError):
            validate_cursor("run_demo", 1, "run_demo:2")
        with self.assertRaises(ContractError):
            validate_sse_event("run_demo:19", "run.created", event("run.created"))


if __name__ == "__main__":
    unittest.main()
