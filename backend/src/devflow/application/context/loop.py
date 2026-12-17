"""Admission rules for appending and replaying Agent loop events."""

from devflow.agent.decisions import LoopEvent, LoopPolicy, LoopState, LoopUpdate, record_loop_event
from devflow.application.common.errors import AdmissionDenied


def pending_event(previous: LoopState, update: LoopUpdate) -> LoopEvent | None:
    """Return the single new event, or None for a replay requiring a history check."""
    known = {event.event_id for event in previous.events}
    additions = [event for event in update.state.events if event.event_id not in known]
    if len(additions) == 1:
        return additions[0]
    if previous.events and update.replayed and update.state == previous:
        return None
    raise AdmissionDenied("AGENT_LOOP_EVENT_REQUIRED")


def require_replay(current: LoopState, previous: LoopState, update: LoopUpdate, policy: LoopPolicy) -> None:
    """Allow newer commits only when the original history remains intact."""
    if current.events[: len(previous.events)] != previous.events:
        raise AdmissionDenied("AGENT_LOOP_VERSION_CONFLICT")
    if not any(record_loop_event(previous, item, policy) == update for item in previous.events):
        raise AdmissionDenied("AGENT_LOOP_EVENT_CONFLICT")
