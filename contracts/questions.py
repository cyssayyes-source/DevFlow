"""Pure question contract checks; callers still need transactional admission checks."""

import json
from datetime import datetime, timezone

from jsonschema import Draft202012Validator, SchemaError

from .validation import ContractError, validate


def validate_response_schema(response_schema: dict) -> None:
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


def validate_question(question: dict) -> None:
    validate("question.schema.json", question, "QuestionRequest")
    validate_response_schema(question["response_schema"])


def validate_answer(question: dict, command: dict, run_status: str, *, now: datetime | None = None) -> None:
    """Check a snapshot; the backend must repeat these checks inside its write transaction."""
    validate_question(question)
    validate("question.schema.json", command, "AnswerCommand")
    if len(json.dumps(command, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")) > 65536:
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
