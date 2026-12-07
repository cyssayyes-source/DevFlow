"""Explicit role preparation for adopted model-attempt.v1 request envelopes.

Output artifacts and candidates retain their frozen model.v2/agent.v2 formats.
Runtime must establish adoption and bind the complete original request/result;
an output alone does not contain the request ID or attempt number.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from contracts.model_attempt_v1 import encode_attempt_document
from devflow.agent import role_output as common
from devflow.agent import role_output_v2 as generic
from devflow.agent.decisions import (
    AcceptanceCriterion, DecisionBasis, DecisionSource, PlanPointer, PlanRequirements,
    RoleDecision,
)
from devflow.infrastructure.models.attempt_documents import validate_attempt_output
from devflow.infrastructure.models.documents_v2 import decode_model_document
from devflow.runtime.ports.agent import ToolGroup
from devflow.runtime.ports.context import Role


@dataclass(frozen=True, slots=True)
class PreparedAttemptRoleOutput(common.PreparedRoleOutput):
    """Process-local candidate with the complete new-envelope request digest."""


def _decode_output(content: bytes, request: dict[str, Any]) -> dict[str, Any]:
    output = decode_model_document("ModelOutput", content)
    validate_attempt_output(output, request=request)
    return output


def prepare_attempt_role_output(
    *, role: Role, expected_schema: str, source: DecisionSource,
    current_basis: DecisionBasis, request: Mapping[str, Any],
    response_ref: Mapping[str, Any], response_bytes: bytes,
    known_evidence_ids: frozenset[str],
    current_criteria: tuple[AcceptanceCriterion, ...] = (),
    plan_pointer: PlanPointer | None = None,
    plan_requirements: PlanRequirements | None = None,
    question_key: str | None = None,
) -> PreparedAttemptRoleOutput:
    """Prepare without changing the original request or performing any I/O."""
    return generic._prepare_role_output(
        role=role, expected_schema=expected_schema, source=source, current_basis=current_basis,
        request=request, response_ref=response_ref, response_bytes=response_bytes,
        known_evidence_ids=known_evidence_ids, current_criteria=current_criteria,
        plan_pointer=plan_pointer, plan_requirements=plan_requirements, question_key=question_key,
        encode_request=lambda value: encode_attempt_document("ModelAttemptRequest", dict(value)),
        decode_output=_decode_output, prepared_type=PreparedAttemptRoleOutput,
    )


def bind_attempt_role_output(
    prepared: PreparedAttemptRoleOutput, *, registered_ref: Mapping[str, Any],
    source: DecisionSource, tool_group: ToolGroup | None = None,
) -> RoleDecision:
    """Bind exact registered bytes; A still owns admission and call mapping."""
    common._require(type(prepared) is PreparedAttemptRoleOutput)
    candidate = generic.PreparedGenericRoleOutput(
        prepared.role, prepared.kind, prepared.content, prepared.sha256,
        prepared.source_sha256, prepared.request_sha256, prepared.response_sha256,
    )
    return generic.bind_generic_role_output(
        candidate, registered_ref=registered_ref, source=source, tool_group=tool_group,
    )
