"""Plan continuity and semantic acceptance rules."""

from contracts.validation import loads

from devflow.agent.decisions import PlanPointer, PlanStep
from devflow.agent.ports import AcceptanceEvidence
from devflow.application.common.errors import AdmissionDenied


def require_next_plan(pointer: PlanPointer, previous: PlanPointer | None) -> None:
    if previous is None:
        if pointer.version == 1:
            return
    elif pointer.plan_id == previous.plan_id and pointer.version == previous.version + 1:
        return
    raise AdmissionDenied("AGENT_PLAN_VERSION_CONFLICT")


def semantic_evidence(
    step: PlanStep, accepted: frozenset[str], candidate_document: str, reference: str
) -> tuple[AcceptanceEvidence, ...]:
    if not set(step.depends_on) <= accepted:
        raise AdmissionDenied("AGENT_DEPENDENCY_NOT_ACCEPTED")
    if any(item.kind != "semantic" for item in step.acceptance):
        raise AdmissionDenied("AGENT_AUTHORITATIVE_EVIDENCE_UNAVAILABLE")
    if set(loads(candidate_document)["criterion_ids"]) != {item.criterion_id for item in step.acceptance}:
        raise AdmissionDenied("AGENT_ACCEPTANCE_CRITERIA_MISMATCH")
    return tuple(
        AcceptanceEvidence(item.criterion_id, "semantic", "passed", True, reference) for item in step.acceptance
    )
