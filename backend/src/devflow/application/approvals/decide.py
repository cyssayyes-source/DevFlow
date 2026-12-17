"""Decision validation and compare-and-set rules for a pending approval."""

from dataclasses import dataclass
from typing import Any, Literal

from contracts.validation import validate
from devflow.application.common.errors import AdmissionDenied


@dataclass(frozen=True, slots=True)
class ApprovalDecision:
    decision: Literal["approve", "deny"]
    approval_revision: int
    expected_approval_version: int
    expected_run_version: int

    @classmethod
    def parse(cls, request: dict[str, Any]) -> "ApprovalDecision":
        validate("api.schema.json", request, "ApprovalDecisionRequest", version=2)
        for key in ("approval_revision", "expected_run_version", "expected_approval_version"):
            if type(request[key]) is not int:
                raise ValueError("Decision counters must be integers")
        return cls(**request)

    def transition(
        self, *, approval_id: str, blocking_id: str | None, run_status: str, approval_status: str,
        parked: bool, revision: int, approval_version: int, run_version: int,
    ) -> Literal["approved", "denied"]:
        """Check fresh state after receipt replay and before recording an intent."""
        if (run_status != "waiting_approval" or approval_status != "pending"
                or not parked or blocking_id != approval_id):
            raise AdmissionDenied("APPROVAL_NOT_PENDING")
        if (self.approval_revision, self.expected_approval_version, self.expected_run_version) != (
            revision, approval_version, run_version,
        ):
            raise AdmissionDenied("APPROVAL_VERSION_CONFLICT")
        return "approved" if self.decision == "approve" else "denied"
