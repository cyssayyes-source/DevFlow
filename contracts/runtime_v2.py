"""Pure v2 snapshot guards; no database writes, execution or checkpoint access.

Callers must authenticate evidence and repeat CAS predicates inside transactions.
Passing these checks does not establish durability, global uniqueness, process
retirement, budget availability, workspace ownership or permission to execute.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .questions import validate_question_publishability
from .validation import ContractError, validate, validate_run_invariants


SCHEMA = "https://schemas.devflow.invalid/v2/runtime.schema.json"
COMMON = "https://schemas.devflow.invalid/v1/common.schema.json"
TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


def _reject(code: str) -> None:
    raise ContractError(code, code)


def _record(value: dict[str, Any], definition: str) -> None:
    validate(SCHEMA, value, definition)


def validate_runtime_snapshot(run: dict[str, Any]) -> None:
    _record(run, "RuntimeSnapshot")
    if run["applied_input_seq"] > run["received_input_seq"]:
        _reject("INPUT_WATERMARK_CONFLICT")
    if run["status"] == "waiting_input" and run["blocking_question_id"] is None:
        _reject("QUESTION_BINDING_CONFLICT")
    if run["status"] == "waiting_approval" and run["blocking_approval_id"] is None:
        _reject("APPROVAL_BINDING_CONFLICT")
    if run["status"] in TERMINAL and (run["blocking_approval_id"] is not None or run["blocking_question_id"] is not None):
        _reject("TERMINAL_WAIT_CONFLICT")


def _nonterminal(run: dict[str, Any]) -> None:
    validate_runtime_snapshot(run)
    if run["status"] in TERMINAL:
        _reject("RUN_TERMINAL")


def _execution_ready(run: dict[str, Any], *, allow_pause: bool = False) -> None:
    _nonterminal(run)
    if run["status"] != "running" or run["cancel_requested_at"] is not None:
        _reject("RUN_NOT_READY")
    if not allow_pause and run["pause_status"] != "active":
        _reject("RUN_PAUSED")
    if run["received_input_seq"] != run["applied_input_seq"]:
        _reject("INPUTS_PENDING")


def _epoch(run: dict[str, Any], value: int) -> None:
    validate(COMMON, value, "Version")
    if value != run["execution_epoch"]:
        _reject("EXECUTION_EPOCH_CONFLICT")


def _no_blocking_wait(run: dict[str, Any]) -> None:
    if run["blocking_approval_id"] is not None or run["blocking_question_id"] is not None:
        _reject("RUN_WAIT_NOT_CONSUMED")


def _version(current: int, expected: int) -> None:
    validate(COMMON, expected, "Version")
    if current != expected:
        _reject("VERSION_CONFLICT")


def _checkpoint_owner(run: dict[str, Any], evidence: dict[str, Any]) -> None:
    for field in ("run_id", "graph_thread_id", "graph_version", "state_schema_version", "execution_epoch"):
        if evidence[field] != run[field]:
            _reject("CHECKPOINT_BINDING_CONFLICT")


def _application(application: dict[str, Any]) -> None:
    _record(application, "InputApplication")
    if (
        application["from_seq"] != application["expected_applied_input_seq"] + 1
        or application["to_seq"] < application["from_seq"]
        or application["context_revision"] != application["previous_context_revision"] + 1
    ):
        _reject("INPUT_APPLICATION_CONFLICT")


def validate_input_preparation(run: dict[str, Any], application: dict[str, Any], *, existing_prepared: dict[str, Any] | None = None) -> None:
    """Check the proposed batch against a complete prepared-batch lookup snapshot."""
    _nonterminal(run)
    _application(application)
    _epoch(run, application["execution_epoch"])
    if run["status"] != "running" or run["cancel_requested_at"] is not None:
        _reject("RUN_NOT_READY")
    if run["pause_status"] != "active":
        _reject("RUN_PAUSED")
    _no_blocking_wait(run)
    if application["run_id"] != run["run_id"] or application["status"] != "prepared":
        _reject("INPUT_APPLICATION_CONFLICT")
    if application["checkpoint_ref"] is not None:
        _reject("INPUT_APPLICATION_CONFLICT")
    if (
        application["expected_applied_input_seq"] != run["applied_input_seq"]
        or application["previous_context_revision"] != run["context_revision"]
        or application["to_seq"] > run["received_input_seq"]
    ):
        _reject("INPUT_APPLICATION_CONFLICT")
    if existing_prepared is not None:
        _application(existing_prepared)
        if existing_prepared != application:
            _reject("INPUT_APPLICATION_ALREADY_PREPARED")


def validate_input_confirmation(
    run: dict[str, Any], application: dict[str, Any], evidence: dict[str, Any], *, execution_epoch: int, expected_checkpoint_ref: str
) -> str:
    """Return confirm/already_confirmed without modifying a snapshot or terminal Run."""
    _nonterminal(run)
    _application(application)
    _record(evidence, "InputCheckpointEvidence")
    _epoch(run, execution_epoch)
    _epoch(run, application["execution_epoch"])
    validate(COMMON, expected_checkpoint_ref, "OpaqueReference")
    _checkpoint_owner(run, evidence)
    for field in ("run_id", "execution_epoch", "batch_id", "from_seq", "to_seq", "input_ids_hash", "previous_context_revision", "context_revision"):
        if application[field] != evidence[field]:
            _reject("CHECKPOINT_BINDING_CONFLICT")
    if evidence["checkpoint_ref"] != expected_checkpoint_ref or evidence["applied_input_seq"] != application["to_seq"]:
        _reject("CHECKPOINT_BINDING_CONFLICT")
    if application["checkpoint_ref"] not in (None, expected_checkpoint_ref):
        _reject("CHECKPOINT_BINDING_CONFLICT")
    if application["status"] == "confirmed":
        if run["applied_input_seq"] < application["to_seq"] or run["context_revision"] < application["context_revision"]:
            _reject("INPUT_APPLICATION_CONFLICT")
        return "already_confirmed"
    if application["status"] != "prepared":
        _reject("INPUT_APPLICATION_NOT_PREPARED")
    if (
        run["applied_input_seq"] != application["expected_applied_input_seq"]
        or run["context_revision"] != application["previous_context_revision"]
        or run["received_input_seq"] < application["to_seq"]
    ):
        _reject("INPUT_APPLICATION_CONFLICT")
    return "confirm"


def _model_owner(run: dict[str, Any], step: dict[str, Any], attempt: dict[str, Any]) -> None:
    _record(step, "ModelStep")
    _record(attempt, "ModelAttempt")
    if step["run_id"] != run["run_id"] or attempt["run_id"] != run["run_id"] or attempt["model_step_id"] != step["id"]:
        _reject("MODEL_OWNERSHIP_CONFLICT")


def _model_context(run: dict[str, Any], step: dict[str, Any]) -> None:
    if step["based_input_seq"] != run["applied_input_seq"] or step["context_revision"] != run["context_revision"]:
        _reject("MODEL_CONTEXT_SUPERSEDED")


def validate_model_start(
    run: dict[str, Any], step: dict[str, Any], attempt: dict[str, Any], *, expected_step_version: int, previous_attempt: dict[str, Any] | None = None
) -> None:
    """Check ownership before reserving a request; prior-attempt lookup must be complete."""
    _execution_ready(run)
    _no_blocking_wait(run)
    _model_owner(run, step, attempt)
    _model_context(run, step)
    _version(step["version"], expected_step_version)
    _epoch(run, attempt["execution_epoch"])
    if step["status"] not in {"prepared", "retry_wait"} or step["current_attempt_id"] is not None or step["accepted_attempt_id"] is not None:
        _reject("MODEL_STEP_NOT_READY")
    if attempt["status"] != "reserved" or attempt["local_finished_at"] is not None or attempt["response_ref"] is not None or attempt["response_complete"]:
        _reject("MODEL_ATTEMPT_NOT_NEW")
    if previous_attempt is None:
        if step["status"] != "prepared" or attempt["attempt_no"] != 1:
            _reject("MODEL_PREVIOUS_ATTEMPT_REQUIRED")
        return
    _model_owner(run, step, previous_attempt)
    if (
        step["status"] != "retry_wait"
        or previous_attempt["id"] == attempt["id"]
        or attempt["attempt_no"] != previous_attempt["attempt_no"] + 1
        or previous_attempt["execution_epoch"] > run["execution_epoch"]
        or previous_attempt["status"] not in {"failed", "cancelled", "unknown"}
    ):
        _reject("MODEL_RETRY_CONFLICT")
    if previous_attempt["local_finished_at"] is None or previous_attempt["local_retirement_ref"] is None:
        _reject("MODEL_ATTEMPT_NOT_RETIRED")


def validate_model_retirement(run: dict[str, Any], step: dict[str, Any], attempt: dict[str, Any], *, expected_step_version: int) -> None:
    """Validate recorded local-stop evidence before releasing current attempt ownership."""
    _nonterminal(run)
    _model_owner(run, step, attempt)
    _version(step["version"], expected_step_version)
    _epoch(run, attempt["execution_epoch"])
    if step["current_attempt_id"] != attempt["id"]:
        _reject("MODEL_ATTEMPT_NOT_CURRENT")
    if attempt["local_finished_at"] is None or attempt["local_retirement_ref"] is None:
        _reject("MODEL_ATTEMPT_NOT_RETIRED")


def validate_model_acceptance(run: dict[str, Any], step: dict[str, Any], attempt: dict[str, Any], *, expected_step_version: int) -> str:
    """Reject stale/partial responses; paused current requests may finish bookkeeping."""
    _execution_ready(run, allow_pause=True)
    _model_owner(run, step, attempt)
    validate(COMMON, expected_step_version, "Version")
    _epoch(run, attempt["execution_epoch"])
    if attempt["status"] != "completed" or not attempt["response_complete"]:
        _reject("MODEL_RESPONSE_INCOMPLETE")
    if step["status"] == "completed" and step["accepted_attempt_id"] == attempt["id"] and step["response_ref"] == attempt["response_ref"]:
        return "already_accepted"
    _version(step["version"], expected_step_version)
    _model_context(run, step)
    if step["status"] != "requesting" or step["current_attempt_id"] != attempt["id"] or step["accepted_attempt_id"] is not None:
        _reject("MODEL_ATTEMPT_NOT_CURRENT")
    return "accept"


def validate_question_publication(
    run: dict[str, Any], question: dict[str, Any], evidence: dict[str, Any], *, expected_question_version: int, server_now: datetime
) -> None:
    """Use transaction-time server_now; expiry timers are not publication authority."""
    _execution_ready(run, allow_pause=True)
    validate_question_publishability(question)
    _record(evidence, "QuestionWaitEvidence")
    _version(question["version"], expected_question_version)
    _checkpoint_owner(run, evidence)
    if not isinstance(server_now, datetime) or server_now.tzinfo is None or server_now.utcoffset() is None:
        _reject("SERVER_TIME_REQUIRED")
    if question["status"] != "preparing":
        _reject("QUESTION_NOT_PREPARING")
    if question["run_id"] != run["run_id"] or run["blocking_question_id"] != question["question_id"] or run["blocking_approval_id"] is not None:
        _reject("QUESTION_BINDING_CONFLICT")
    for field in ("question_id", "question_revision", "context_revision", "based_input_seq"):
        if question[field] != evidence[field]:
            _reject("QUESTION_BINDING_CONFLICT")
    if question["context_revision"] != run["context_revision"] or question["based_input_seq"] != run["applied_input_seq"]:
        _reject("QUESTION_CONTEXT_SUPERSEDED")
    if "expires_at" in question:
        try:
            expires_at = datetime.fromisoformat(question["expires_at"].replace("Z", "+00:00"))
        except ValueError:
            _reject("QUESTION_EXPIRY_INVALID")
        if expires_at <= server_now:
            _reject("QUESTION_EXPIRED")


def validate_artifact_projection(raw: dict[str, Any], projection: dict[str, Any]) -> None:
    _record(raw, "ArtifactMetadata")
    _record(projection, "ArtifactMetadata")
    if (
        raw["classification"] != "restricted_raw"
        or projection["classification"] != "redacted_projection"
        or projection["source_artifact_id"] != raw["id"]
        or raw["id"] == projection["id"]
        or raw["run_id"] != projection["run_id"]
    ):
        _reject("ARTIFACT_PROJECTION_CONFLICT")


def preflight_v1_run(run: dict[str, Any]) -> str:
    """Read legacy history safely; never invent v2 epoch, provider or ownership facts."""
    validate_run_invariants(run)
    return "read_only" if run["status"] in TERMINAL else "recovery_required"
