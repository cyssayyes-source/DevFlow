"""Select and verify plan evidence used in Agent context."""

from collections.abc import Callable, Sequence
from dataclasses import asdict
from hashlib import sha256
from typing import Any, cast

from contracts.validation import loads
from devflow.agent.agent_documents import decode_agent_document, encode_agent_document
from devflow.agent.decisions import DecisionBasis, DecisionSource, PlanDocument
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.common.errors import AdmissionDenied
from devflow.application.runs.ports import RunRow
from devflow.tools.validation import canonical_bytes


MAX_ACCEPTANCES = 128


def collect_evidence(
    rows: Sequence[RunRow],
    plan: PlanDocument,
    *,
    excluding_assembly: str | None,
    check_source: Callable[[DecisionBasis], None],
    reference: Callable[[str], ArtifactRef],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in rows:
        source = cast(DecisionSource, decode_agent_document(row["source"].encode(), expected_type=DecisionSource))
        basis = source.basis
        if (
            basis.plan != plan.pointer
            or basis.execution_epoch != plan.basis.execution_epoch
            or basis.applied_input_seq != plan.basis.applied_input_seq
            or basis.context_revision != plan.basis.context_revision
            or basis.sources.assembly_id == excluding_assembly
        ):
            continue
        if (
            row["step_status"] != "completed"
            or row["attempt_status"] != "completed"
            or row["accepted_attempt_id"] != row["attempt_id"]
            or row["local_retirement_ref"] is None
            or row["step_basis"] != encode_agent_document(basis).decode()
            or source.response_ref != row["response_ref"]
            or sha256(row["candidate_document"].encode()).hexdigest() != row["candidate_hash"]
        ):
            raise AdmissionDenied("AGENT_EVIDENCE_ADOPTION_MISMATCH")
        try:
            check_source(basis)
        except AdmissionDenied:
            continue
        artifact = reference(row["candidate_ref"])
        if artifact.sha256 != row["candidate_hash"]:
            raise AdmissionDenied("AGENT_EVIDENCE_ADOPTION_MISMATCH")
        result.append(
            {
                "evidence_id": artifact.artifact_id,
                "kind": "semantic_candidate",
                "source": loads(row["source"]),
                "candidate": loads(row["candidate_document"]),
                "candidate_ref": asdict(artifact),
            }
        )
        if len(result) > 128:
            raise AdmissionDenied("AGENT_EVIDENCE_LIMIT")
    return result


def collect_acceptances(
    rows: Sequence[RunRow],
    plan: PlanDocument,
    evidence: list[dict[str, Any]],
    *,
    excluding_assembly: str | None,
    check_source: Callable[[DecisionBasis], None],
    bound_snapshot: Callable[[DecisionBasis], dict[str, Any]],
) -> list[dict[str, str]]:
    if len(rows) > MAX_ACCEPTANCES:
        raise AdmissionDenied("AGENT_ACCEPTANCE_LIMIT")
    steps = {item.step_id: item for item in plan.steps}
    accepted: dict[str, str] = {}
    by_id = {item["evidence_id"]: item for item in evidence}
    for row in rows:
        step_id = row["step_id"]
        basis = cast(DecisionBasis, decode_agent_document(row["basis"].encode(), expected_type=DecisionBasis))
        if (
            basis.sources.assembly_id == excluding_assembly
            or basis.step_id != step_id
            or step_id not in steps
            or not set(steps[step_id].depends_on) <= accepted.keys()
        ):
            continue
        try:
            check_source(basis)
            check_acceptance_evidence(bound_snapshot(basis), basis, plan, by_id)
        except AdmissionDenied:
            continue
        accepted[step_id] = row["id"]
    return [{"step_id": step_id, "acceptance_ref": ref} for step_id, ref in accepted.items()]


def check_acceptance_evidence(
    original: dict[str, Any], accepted: DecisionBasis, plan: PlanDocument, evidence: dict[str, dict[str, Any]]
) -> None:
    if (
        original["role"] != "evaluator"
        or accepted.step_id is None
        or (
            accepted.run_id,
            accepted.execution_epoch,
            accepted.applied_input_seq,
            accepted.context_revision,
            accepted.plan,
        )
        != (
            plan.basis.run_id,
            plan.basis.execution_epoch,
            plan.basis.applied_input_seq,
            plan.basis.context_revision,
            plan.pointer,
        )
    ):
        raise AdmissionDenied("AGENT_ACCEPTANCE_SUPERSEDED")
    expected = {item["evidence_id"]: item for item in original["evidence"]}
    if any(
        key not in evidence or canonical_bytes(evidence[key]) != canonical_bytes(item) for key, item in expected.items()
    ):
        raise AdmissionDenied("AGENT_ACCEPTANCE_SUPERSEDED")
    if any(
        key not in expected and item["source"]["value"]["basis"]["step_id"] == accepted.step_id
        for key, item in evidence.items()
    ):
        raise AdmissionDenied("AGENT_ACCEPTANCE_SUPERSEDED")
