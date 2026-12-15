"""Stable public projections of durable Run facts."""

from __future__ import annotations

from typing import Any

from contracts.validation import loads, validate, validate_run_invariants
from devflow.application.runs.ports import RunRow


def run_projection(row: RunRow, configuration: dict[str, Any]) -> dict[str, Any]:
    """Project current facts without authorizing incomplete records."""
    keys = set(row.keys())
    result = {key: row[key] for key in (
        "id", "session_id", "workspace_id", "status", "version", "pause_status",
        "pause_generation", "received_input_seq", "applied_input_seq", "context_revision",
        "last_event_seq", "created_at", "started_at", "finished_at", "cancel_requested_at",
    )}
    result.update(
        execution_mode=configuration["execution_mode"],
        provider_id=configuration["model"]["provider_id"],
        model_id=configuration["model"]["model_id"],
        api_profile=configuration["model"]["api_profile"],
        blocking_approval_id=row["blocking_approval_id"] if "blocking_approval_id" in keys else None,
        blocking_question_id=row["blocking_question_id"] if "blocking_question_id" in keys else None,
        validation_status=row["validation_status"] if "validation_status" in keys else "not_run",
        retry_of_run_id=row["retry_of_run_id"] if "retry_of_run_id" in keys else None,
    )
    for key in ("result_message_id", "pause_requested_at", "paused_at", "error_code", "error_summary", "recovery_reason"):
        if key in keys and row[key] is not None:
            result[key] = row[key]
    validate_run_invariants(result, version=2)
    return result


def input_projection(row: RunRow) -> dict[str, Any]:
    payload = loads(row['payload'])
    result = {key: row[key] for key in ('id', 'run_id', 'input_seq', 'kind', 'message_id',
                                      'received_at', 'status', 'payload_hash')}
    if row['kind'] == 'guidance':
        result['text'] = payload['text']
    else:
        result.update(question_id=row['question_id'], question_revision=row['question_revision'],
                      disposition=payload['disposition'])
        if 'values' in payload:
            result['values'] = payload['values']
    if row['not_applied_reason'] is not None:
        result['not_applied_reason'] = row['not_applied_reason']
    validate('api.schema.json', result, 'InputEntry', version=2)
    return result
