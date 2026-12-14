"""Best-effort publication of one already committed model usage revision."""

from __future__ import annotations

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.integrations.telemetry.ports import NoopTelemetry, TelemetrySink
from devflow.runtime.telemetry import offer_committed, project_model_attempt


def publish_model_evidence(database: SqliteDatabase, sink: TelemetrySink | None,
                           attempt_id: str, revision: int) -> None:
    """Publish the exact absolute evidence after its original writer closes."""
    if sink is None or isinstance(sink, NoopTelemetry):
        return
    try:
        row = database.read_one(
            "SELECT a.id,a.run_id,a.model_step_id,a.execution_epoch,a.status,"
            "a.local_retirement_ref,a.reserved_at,a.started_at,a.local_finished_at,a.error_code,"
            "s.accepted_attempt_id,"
            "json_extract(a.request,'$.step.model_profile.provider_id') AS provider_id,"
            "json_extract(a.request,'$.step.model_profile.model_id') AS model_id,"
            "json_extract(a.request,'$.step.model_profile.api_profile') AS api_profile,"
            "e.recorded_at,"
            "json_extract(e.usage,'$.input_tokens') AS input_tokens,"
            "json_extract(e.usage,'$.output_tokens') AS output_tokens,"
            "json_extract(e.usage,'$.cached_input_tokens') AS cached_input_tokens,"
            "json_extract(e.usage,'$.measurement_quality') AS measurement_quality "
            "FROM model_attempts a JOIN model_steps s ON s.id=a.model_step_id AND s.run_id=a.run_id "
            "JOIN model_usage_evidence e ON e.attempt_id=a.id WHERE a.id=? AND e.revision=?",
            (attempt_id, revision),
        )
        if row is None:
            return
        fact = dict(row)
        event = project_model_attempt(fact, revision=revision, occurred_at=fact["recorded_at"],
            adopted=fact["accepted_attempt_id"] == attempt_id,
            profile={key: fact[key] for key in ("provider_id", "model_id", "api_profile")},
            usage={key: fact[key] for key in (
                "input_tokens", "output_tokens", "cached_input_tokens", "measurement_quality")})
        offer_committed(sink, event)
    except Exception:
        return
