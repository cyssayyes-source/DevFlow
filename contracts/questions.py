"""Pure question contract checks; callers still need transactional admission checks."""

import json
import math
from datetime import datetime, timezone
from typing import Any

from jsonschema import Draft202012Validator, SchemaError

from .validation import ContractError, validate


ANSWER_BYTE_LIMIT = 65536
_MAX_VERSION = 9007199254740991


def _json_size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))


def validate_response_schema(response_schema: dict[str, Any]) -> None:
    """Accept only the bounded, non-recursive question schema dialect."""
    validate("question.schema.json", response_schema, "ResponseSchema")
    try:
        Draft202012Validator.check_schema(response_schema)
    except SchemaError:
        raise ContractError("Invalid question response schema") from None
    fields = response_schema["properties"]
    if not set(response_schema["required"]).issubset(fields):
        raise ContractError("Question required fields must exist in properties")
    for field in fields.values():
        for lower, upper in (("minLength", "maxLength"), ("minItems", "maxItems"), ("minimum", "maximum")):
            if lower in field and upper in field and field[lower] > field[upper]:
                raise ContractError("Question field has inverted bounds")
        if field["type"] == "array" and field["maxItems"] > len(field["items"]["enum"]):
            raise ContractError("Question field exceeds available choices")


def validate_question(question: dict[str, Any]) -> None:
    """Validate stored shape without applying new-publication admission rules."""
    validate("question.schema.json", question, "QuestionRequest")
    validate_response_schema(question["response_schema"])


def _answer_witness(field: dict[str, Any]) -> object:
    kind = field["type"]
    if kind == "string":
        if "enum" in field:
            return min(field["enum"], key=_json_size)
        return "a" * field.get("minLength", 0)
    if kind == "array":
        return sorted(field["items"]["enum"], key=_json_size)[:field.get("minItems", 0)]
    if kind == "boolean":
        return True
    lower, upper = field["minimum"], field["maximum"]
    first, last = math.ceil(lower), math.floor(upper)
    if kind == "integer":
        if first > last:
            raise ContractError("Question field has no legal integer", "QUESTION_UNANSWERABLE")
        return min(max(0, first), last)
    candidates = [lower, upper]
    if first <= last:
        candidates.append(min(max(0, first), last))
    return min(candidates, key=_json_size)


def validate_question_publishability(question: dict[str, Any]) -> None:
    """Require a legal bounded answer before creating or publishing a new wait.

    Text and choices use their shortest encoding; numeric witnesses are
    conservative, not a search for the shortest possible decimal spelling.
    Reserve the full version width so publishing cannot invalidate the budget.
    """
    validate_question(question)
    schema = question["response_schema"]
    witnesses = {name: _answer_witness(field) for name, field in schema["properties"].items()}
    command = {
        "question_revision": question["question_revision"],
        "expected_question_version": _MAX_VERSION,
        "disposition": "submitted",
        "values": {name: witnesses[name] for name in schema["required"]},
    }
    validate("question.schema.json", command, "AnswerCommand")
    if not Draft202012Validator(schema).is_valid(command["values"]):
        raise ContractError("Question has no supported answer witness", "QUESTION_UNANSWERABLE")
    if _json_size(command) > ANSWER_BYTE_LIMIT:
        raise ContractError("Question answer exceeds publication budget", "QUESTION_ANSWER_TOO_LARGE")


def validate_answer(question: dict[str, Any], command: dict[str, Any], run_status: str, *, now: datetime | None = None) -> None:
    """Check a snapshot; the backend must repeat these checks inside its write transaction."""
    validate_question(question)
    validate("question.schema.json", command, "AnswerCommand")
    if _json_size(command) > ANSWER_BYTE_LIMIT:
        raise ContractError("INPUT_TOO_LARGE", "INPUT_TOO_LARGE")
    if run_status != "waiting_input":
        raise ContractError("RUN_NOT_READY", "RUN_NOT_READY")
    if question["status"] != "pending":
        raise ContractError("QUESTION_NOT_PENDING", "QUESTION_NOT_PENDING")
    if command["question_revision"] != question["question_revision"] or command["expected_question_version"] != question["version"]:
        raise ContractError("VERSION_CONFLICT", "VERSION_CONFLICT")
    if "expires_at" in question:
        current_time = now if now is not None else datetime.now(timezone.utc)
        if not isinstance(current_time, datetime) or current_time.tzinfo is None or current_time.utcoffset() is None:
            raise ContractError("Answer validation time must include a timezone")
        try:
            expires_at = datetime.fromisoformat(question["expires_at"].replace("Z", "+00:00"))
        except ValueError:
            raise ContractError("Question expiry is outside the supported timestamp range") from None
        if expires_at <= current_time:
            raise ContractError("QUESTION_NOT_PENDING", "QUESTION_NOT_PENDING")
    if command["disposition"] == "skipped":
        if not question["allow_skip"]:
            raise ContractError("QUESTION_SKIP_NOT_ALLOWED", "QUESTION_SKIP_NOT_ALLOWED")
        return
    if not Draft202012Validator(question["response_schema"]).is_valid(command["values"]):
        raise ContractError("Answer does not satisfy the published question schema")
