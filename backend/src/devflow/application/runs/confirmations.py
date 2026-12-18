"""Confirm settled graph receipts without repeating graph mutations."""

from dataclasses import dataclass
from typing import Protocol

from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.graph import (
    AppliedInputs,
    DrainEvidence,
    GraphIdentity,
    GraphPort,
    GraphPosition,
    InputBatch,
    WaitBinding,
    WaitEvidence,
)
from devflow.application.runs.retirement import verified_drain


class WaitLedger(Protocol):
    def pending_bindings(self, identity: GraphIdentity) -> tuple[WaitBinding, ...]: ...

    def confirm_wait(
        self, identity: GraphIdentity, binding: WaitBinding, evidence: WaitEvidence, segment_id: str
    ) -> None: ...


class InputLedger(Protocol):
    def confirm_application(self, identity: GraphIdentity, applied: AppliedInputs, segment_id: str) -> None: ...


@dataclass(frozen=True)
class SegmentReceipt:
    waits: tuple[WaitEvidence, ...]
    applied: AppliedInputs | None


class GraphConfirmations:
    def __init__(self, human: WaitLedger | None, inputs: InputLedger | None) -> None:
        self._human = human
        self._inputs = inputs

    def needs_inspection(self, identity: GraphIdentity) -> bool:
        return self._human is not None and bool(self._human.pending_bindings(identity))

    async def collect(self, driver: GraphPort, identity: GraphIdentity) -> tuple[WaitEvidence, ...]:
        if self._human is None:
            return ()
        return tuple([await driver.inspect_wait(binding) for binding in self._human.pending_bindings(identity)])

    async def inspect_settled(self, driver: GraphPort, position: GraphPosition) -> tuple[WaitEvidence, ...]:
        if await driver.inspect() != position:
            raise AdmissionDenied("GRAPH_POSITION_CONFLICT")
        return await self.collect(driver, position.identity)

    def confirm_replay(
        self,
        position: GraphPosition,
        segment_id: str,
        batch: InputBatch | None,
        inspection: tuple[tuple[WaitEvidence, ...], DrainEvidence] | None,
    ) -> None:
        waits: tuple[WaitEvidence, ...] = ()
        if inspection is not None:
            waits, drain = inspection
            if not verified_drain(drain, position.identity) or drain.checkpoint_id != position.checkpoint_id:
                raise AdmissionDenied("GRAPH_DRAIN_UNVERIFIED")
        applied = AppliedInputs(batch, position) if batch is not None else None
        self.confirm(position.identity, segment_id, SegmentReceipt(waits, applied))

    def confirm(self, identity: GraphIdentity, segment_id: str, receipt: SegmentReceipt) -> None:
        if self._human is not None:
            for item in receipt.waits:
                self._human.confirm_wait(identity, item.binding, item, segment_id)
        if receipt.applied is not None:
            if self._inputs is None:
                raise AdmissionDenied("INPUT_CONFIRMATION_REQUIRED")
            self._inputs.confirm_application(identity, receipt.applied, segment_id)
