"""Best-effort publication of one already committed model usage revision."""

from __future__ import annotations

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.integrations.telemetry.ports import NoopTelemetry, TelemetrySink
from devflow.infrastructure.sqlite.repositories.telemetry import model_attempt_evidence
from devflow.runtime.telemetry import offer_committed, project_model_attempt


def publish_model_evidence(database: SqliteDatabase, sink: TelemetrySink | None,
                           attempt_id: str, revision: int) -> None:
    """Publish the exact absolute evidence after its original writer closes."""
    if sink is None or isinstance(sink, NoopTelemetry):
        return
    try:
        with database.snapshot() as connection:
            row = model_attempt_evidence(connection, attempt_id, revision)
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
