"""Optional observation capability supplied by the trusted composition root."""

from typing import Protocol

from devflow.integrations.telemetry.ports import TelemetrySink


class RunTelemetryObserver(TelemetrySink, Protocol):
    @property
    def enabled(self) -> bool: ...

    def watch_run(self, run_id: str) -> bool:
        """Observe an original Run; this grants no execution or recovery authority."""
        ...
