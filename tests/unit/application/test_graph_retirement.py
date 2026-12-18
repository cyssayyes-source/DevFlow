"""Local graph ownership gates before durable retirement evidence is read."""

from dataclasses import replace

import pytest

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.graph import DrainEvidence, GraphIdentity
from devflow.application.runs.retirement import DriverStop, LocalRetirement

OWNER = GraphIdentity("run", "thread", 1, "v1", 1)
PROOF = DrainEvidence(OWNER, True, True, 0, 0, "last")
STOP = DriverStop(True, True, PROOF)
IDLE = LocalRetirement(
    closed=False, drained=False, terminal_drained=False, confirmations_pending=False, work_pending=False, drivers={}
)


def test_unmatched_checkpoint_only_supports_terminal_cleanup():
    assert STOP.matches_checkpoint(OWNER, "last")
    assert not STOP.matches_checkpoint(OWNER, "next")
    local = replace(IDLE, closed=True, drained=True, terminal_drained=True, drivers={1: STOP})
    local.require(OWNER, coordinator_closed=True, quiescent=False, terminal=True)
    with pytest.raises(AdmissionDenied, match="GRAPH_RETIREMENT_UNVERIFIED"):
        local.require(OWNER, coordinator_closed=True, quiescent=False, terminal=False)


@pytest.mark.parametrize(
    "driver",
    [
        replace(STOP, operation_done=False),
        replace(STOP, cleanup_done=False),
        replace(STOP, proof=None),
        replace(STOP, proof=replace(PROOF, identity=replace(OWNER, execution_epoch=2))),
        replace(STOP, proof=replace(PROOF, pending_writes=1)),
        replace(STOP, proof=replace(PROOF, write_failures=1)),
        replace(STOP, proof=replace(PROOF, writers_stopped=False)),
    ],
)
def test_terminal_cleanup_requires_every_original_driver(driver):
    assert not replace(IDLE, drivers={1: STOP, 2: driver}).ready(OWNER, terminal=True)


def test_quiescence_checks_pending_receipts_before_other_work():
    IDLE.require(OWNER, coordinator_closed=False, quiescent=True, terminal=False)
    pending = replace(IDLE, work_pending=True)
    with pytest.raises(AdmissionDenied, match="GRAPH_QUIESCENCE_UNVERIFIED"):
        replace(pending, confirmations_pending=True).require(
            OWNER, coordinator_closed=False, quiescent=True, terminal=False
        )
    with pytest.raises(AdmissionDenied, match="GRAPH_RETIREMENT_UNVERIFIED"):
        pending.require(OWNER, coordinator_closed=False, quiescent=True, terminal=False)


def test_ordinary_drain_does_not_grant_terminal_confirmation():
    local = replace(IDLE, closed=True, drained=True, confirmations_pending=True)
    local.require(OWNER, coordinator_closed=True, quiescent=False, terminal=False)
    with pytest.raises(AdmissionDenied, match="GRAPH_RETIREMENT_UNVERIFIED"):
        local.require(OWNER, coordinator_closed=True, quiescent=False, terminal=True)
