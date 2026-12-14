"""Trusted ownership of one optional telemetry reader/exporter pair."""

from collections.abc import Callable

from devflow.infrastructure.sqlite import SqliteDatabase
from devflow.infrastructure.sqlite.instance import DataDirectoryLease
from devflow.integrations.telemetry.settings import TelemetrySettings
from devflow.integrations.telemetry.worker import TelemetryBinding, _UnavailableTelemetry, build_bound_telemetry
from devflow.application.common.credentials import SecretValue
from devflow.integrations.telemetry.ports import NoopTelemetry
from devflow.runtime.telemetry_consumer import CommittedTelemetryConsumer


def compose_telemetry(database: SqliteDatabase, *, settings: TelemetrySettings | None = None,
                      secret_reader: Callable[[TelemetryBinding], SecretValue] | None = None,
                      defer_start: bool = False,
                      ) -> CommittedTelemetryConsumer:
    """Default off; no file, environment, renderer or Run selects this target."""
    if settings is not None and type(settings) is not TelemetrySettings:
        return CommittedTelemetryConsumer(database, _UnavailableTelemetry())
    if defer_start and settings is not None and settings.binding is not None and settings.binding.enabled:
        return CommittedTelemetryConsumer(database, NoopTelemetry(), sink_factory=lambda:
            build_bound_telemetry(settings.binding, secret_reader=secret_reader))
    sink = build_bound_telemetry(None if settings is None else settings.binding, secret_reader=secret_reader)
    consumer = CommittedTelemetryConsumer(database, sink)
    try:
        consumer.start()
        return consumer
    except Exception:
        consumer.close(0.2)
        return CommittedTelemetryConsumer(database, _UnavailableTelemetry())


def compose_local_telemetry(database: SqliteDatabase, lease: DataDirectoryLease, *,
                            defer_start: bool = False) -> CommittedTelemetryConsumer:
    """Consume only the binding explicitly provisioned in this leased data domain."""
    try:
        lease.require_held()
        if database.path.parent != lease.directory:
            raise ValueError("Telemetry requires the original backend data directory")
        from .provision import load_local_telemetry
        local = load_local_telemetry(lease.directory)
        return compose_telemetry(database, settings=local.settings, secret_reader=local.resolve,
                                 defer_start=defer_start)
    except Exception:
        return CommittedTelemetryConsumer(database, _UnavailableTelemetry())
