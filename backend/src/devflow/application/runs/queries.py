"""Read-model types and port consumed by the HTTP observation layer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class EventPage:
    events: tuple[dict[str, Any], ...]
    last_event_seq: int


class RunReadQueries(Protocol):
    """Bounded read operations for Run, input, artifact, message and event views."""

    def artifacts(self, run_id: str, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]: ...

    def snapshot(self, run_id: str, *, limit: int = 50, tools_cursor: str | None = None,
                 changes_cursor: str | None = None, validation_cursor: str | None = None) -> dict[str, Any]: ...

    def logical_snapshot(self, run_id: str, *, limit: int = 50, tools_cursor: str | None = None,
                         changes_cursor: str | None = None, validation_cursor: str | None = None,
                         version: int = 1) -> dict[str, Any]: ...

    def inputs(self, run_id: str, *, after_input_seq: int = 0, limit: int = 50) -> dict[str, Any]: ...

    def messages(self, session_id: str, *, cursor: str | None = None, limit: int = 50) -> dict[str, Any]: ...

    def events(self, run_id: str, *, after_seq: int | None = None, last_event_id: str | None = None,
               limit: int = 100) -> EventPage: ...

    def logical_events(self, run_id: str, *, after_seq: int | None = None, last_event_id: str | None = None,
                       limit: int = 100) -> EventPage: ...
