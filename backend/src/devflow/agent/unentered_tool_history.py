"""Verify a later Human child without borrowing an earlier approval receipt."""

from dataclasses import asdict
from typing import Literal

from langgraph.checkpoint.base import CheckpointTuple
from langgraph.types import StateSnapshot

from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.consumed_interrupt import _plain
from devflow.agent.graph_adapter import DurableGraphAdapter, GraphConflict
from devflow.agent.graph_documents import encode_graph_document
from devflow.runtime.ports.agent import WaitEntry, WaitRequest
from devflow.runtime.ports.graph import WaitBinding
from devflow.runtime.ports.graph_recovery import HUMAN_WAIT_MARKER


def _entry(record: CheckpointTuple, binding: WaitBinding, outcome: str) -> WaitEntry:
    try:
        raw = record.checkpoint["channel_values"]["wait_entry"]
        result = WaitEntry(**{**raw, "binding": WaitBinding(**raw["binding"])})
        encode_agent_document(result)
    except (KeyError, TypeError, ValueError):
        raise GraphConflict("Unentered approval lacks a valid original entry") from None
    if _plain(asdict(result.binding)) != _plain(asdict(binding)) or result.outcome != outcome:
        raise GraphConflict("Unentered approval changed its original entry binding or outcome")
    return result


async def verify_unentered_child(driver: DurableGraphAdapter, snapshot: StateSnapshot,
                                 record: CheckpointTuple, parents: dict[str, str], *,
                                 expected_kind: Literal["approval", "question"] = "approval") -> None:
    # Import at the call boundary: both proof paths share the same pinned transition rules.
    from devflow.agent.tool_interrupt_history import _previous, _transition

    values = record.checkpoint["channel_values"]
    try:
        request = WaitRequest(**values["wait_request"])
        binding = WaitBinding(**values["wait_binding"])
        encode_agent_document(request)
        encode_graph_document(binding)
    except (KeyError, TypeError, ValueError):
        raise GraphConflict("Unentered approval has malformed prepared evidence") from None
    if (request.kind != expected_kind or binding.kind != request.kind
            or values.get("wait_protocol_marker") != HUMAN_WAIT_MARKER
            or values.get("wait_consumption") is not None or snapshot.interrupts or record.pending_writes):
        raise GraphConflict("Unentered approval has consumption or unresolved writes")
    if not snapshot.next:
        previous, before = await _previous(driver, record, parents)
        if previous.next != ("post_wait_boundary",) or values.get("wait_route") not in {
                "proceed", "input_sync", "paused", "stopping", "recovery_required"}:
            raise GraphConflict("Unentered approval has no original post-wait return")
        _transition(before, record, previous, {"wait_route"}, set())
        snapshot, record = previous, before
    if snapshot.next == ("post_wait_boundary",):
        _entry(record, binding, "withdrawn_unentered")
        previous, before = await _previous(driver, record, parents)
        if previous.next != ("settle_unentered_wait",):
            raise GraphConflict("Unentered approval lacks its original settlement node")
        _transition(before, record, previous, set(), {"post_wait_boundary"})
        snapshot, record = previous, before
    if snapshot.next == ("settle_unentered_wait",):
        withdrawn = _entry(record, binding, "withdrawn_unentered")
        previous, before = await _previous(driver, record, parents)
        if previous.next == ("await_human",):
            original = _entry(before, binding, "enter")
            if original.dispatch_id != withdrawn.dispatch_id:
                raise GraphConflict("Unentered approval changed its original dispatch")
            _transition(before, record, previous, {"wait_entry", "wait_consumption"}, {"settle_unentered_wait"})
            snapshot, record = previous, before
            previous, before = await _previous(driver, record, parents)
            branch = "await_human"
        else:
            branch = "settle_unentered_wait"
        if previous.next != ("recheck_wait_entry",):
            raise GraphConflict("Unentered approval lacks its original entry check")
        _transition(before, record, previous, {"wait_entry"}, {branch})
        snapshot, record = previous, before
    if snapshot.next != ("recheck_wait_entry",):
        raise GraphConflict("Unentered approval is not a supported original child boundary")
    prepared = record.checkpoint["channel_values"]
    expected = {"identity": asdict(driver.identity), "wait_request": asdict(request),
        "wait_binding": asdict(binding), "wait_consumption": None,
        "wait_protocol_marker": HUMAN_WAIT_MARKER, "branch:to:recheck_wait_entry": None}
    if _plain(prepared) != _plain(expected):
        raise GraphConflict("Unentered approval changed its original preparation")
    previous, before = await _previous(driver, record, parents)
    if previous.next != ("prepare_wait",):
        raise GraphConflict("Unentered approval lacks its original prepare node")
    _transition(before, record, previous,
        {"wait_binding", "wait_consumption", "wait_protocol_marker"}, {"recheck_wait_entry"})
