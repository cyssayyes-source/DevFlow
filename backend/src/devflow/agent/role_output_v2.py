"""Pure role preparation for adopted model.v2 outputs with native ToolRefs."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar, cast

from contracts.validation import ContractError, loads, validate
from devflow.agent import role_output as common
from devflow.agent.agent_documents import encode_agent_document
from devflow.agent.decisions import (
    AcceptanceCriterion, DecisionBasis, DecisionSource, PlanPointer, PlanRequirements,
    RoleDecision, ToolDecision, require_current_basis, validate_role_decision,
)
from devflow.infrastructure.models.documents_v2 import (
    decode_model_document, encode_model_document, validate_model_output,
)
from devflow.runtime.ports.agent import ToolGroup
from devflow.runtime.ports.context import Role


ROLE_OUTPUT_SCHEMA_URI = "https://schemas.devflow.invalid/agent/v2/role-output.schema.json"


@dataclass(frozen=True, slots=True)
class PreparedGenericRoleOutput(common.PreparedRoleOutput):
    """Distinct process-local type; neither old nor new binders infer a protocol."""


_Prepared = TypeVar("_Prepared", bound=common.PreparedRoleOutput)


def encode_tool_candidate(value: Mapping[str, Any]) -> bytes:
    try:
        content = common._json(dict(value))
        document = loads(content)
        schema = common.ENTRY_SCHEMA_URI if document.get("contract_version") == "agent.v3" else ROLE_OUTPUT_SCHEMA_URI
        validate(schema, document, "ToolCallsCandidate")
        common._integers(document, "schema_version")
        validate_model_output(document["model_output"])
        return content
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        raise common.RoleOutputError() from None


def decode_tool_candidate(content: bytes) -> dict[str, Any]:
    try:
        common._require(type(content) is bytes and 0 < len(content) <= common.MAX_CANDIDATE_BYTES)
        value = loads(content)
        common._require(type(value) is dict)
        encode_tool_candidate(value)
        return cast(dict[str, Any], value)
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        raise common.RoleOutputError() from None


def prepare_generic_role_output(
    *, role: Role, expected_schema: str, source: DecisionSource,
    current_basis: DecisionBasis, request: Mapping[str, Any],
    response_ref: Mapping[str, Any], response_bytes: bytes,
    known_evidence_ids: frozenset[str],
    current_criteria: tuple[AcceptanceCriterion, ...] = (),
    plan_pointer: PlanPointer | None = None,
    plan_requirements: PlanRequirements | None = None,
    question_key: str | None = None,
) -> PreparedGenericRoleOutput:
    """Prepare only A's adopted output; no artifact, model or business I/O.

    Role text uses the same role schemas and trusted requirements as agent.v1.
    Native calls retain the whole model.v2 output, including its original
    ToolRefs, catalog, exposure, profile and continuation. Accompanying text is
    retained as evidence and cannot become a second role action.
    """
    return _prepare_role_output(
        role=role, expected_schema=expected_schema, source=source, current_basis=current_basis,
        request=request, response_ref=response_ref, response_bytes=response_bytes,
        known_evidence_ids=known_evidence_ids, current_criteria=current_criteria,
        plan_pointer=plan_pointer, plan_requirements=plan_requirements, question_key=question_key,
        encode_request=lambda value: encode_model_document("ModelAttemptRequest", dict(value)),
        decode_output=lambda content, original: decode_model_document("ModelOutput", content, request=original),
        prepared_type=PreparedGenericRoleOutput,
    )


def _prepare_role_output(
    *, role: Role, expected_schema: str, source: DecisionSource,
    current_basis: DecisionBasis, request: Mapping[str, Any],
    response_ref: Mapping[str, Any], response_bytes: bytes,
    known_evidence_ids: frozenset[str], current_criteria: tuple[AcceptanceCriterion, ...],
    plan_pointer: PlanPointer | None, plan_requirements: PlanRequirements | None,
    question_key: str | None,
    encode_request: Callable[[Mapping[str, Any]], bytes],
    decode_output: Callable[[bytes, dict[str, Any]], dict[str, Any]],
    prepared_type: type[_Prepared],
) -> _Prepared:
    """Share role rules after each explicit entry point selects its codecs."""
    try:
        common._require(expected_schema == common.role_output_schema(role))
        source_bytes = encode_agent_document(source)
        require_current_basis(source.basis, current_basis)
        request_bytes = encode_request(request)
        original = loads(request_bytes)
        step = original["step"]
        common._require(role == step["role"])
        common._context_matches(source, step["context"])
        common._require(source.model_step_id == step["model_step_id"] and source.attempt_id == original["attempt_id"])
        common._require(type(response_bytes) is bytes and 0 < len(response_bytes) <= common.MAX_CANDIDATE_BYTES)
        response = common._artifact(response_ref, response_bytes)
        common._require(response["artifact_id"] == source.response_ref)
        output = decode_output(response_bytes, original)
        common._context_matches(source, output["context"])
        common._known_ids(known_evidence_ids)
        if output["finish_reason"] == "tool_calls":
            common._require(role in {"planner", "actor"})
            kind = "tool_calls"
            candidate = encode_tool_candidate({
                "contract_version": "agent.v3" if role == "planner" else "agent.v2",
                "schema_version": 3 if role == "planner" else 2,
                "kind": kind, "model_output": output,
            })
        else:
            kind, candidate = common._prepare_text_candidate(
                expected_schema=expected_schema, source=source, current_basis=current_basis,
                context=step["context"], content=output["message"]["message"]["content"],
                known_evidence_ids=known_evidence_ids, current_criteria=current_criteria,
                plan_pointer=plan_pointer, plan_requirements=plan_requirements, question_key=question_key,
            )
        return prepared_type(role, kind, candidate, common._hash(candidate),
                             common._hash(source_bytes), common._hash(request_bytes), common._hash(response_bytes))
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        raise common.RoleOutputError() from None


def bind_generic_role_output(
    prepared: PreparedGenericRoleOutput, *, registered_ref: Mapping[str, Any],
    source: DecisionSource, tool_group: ToolGroup | None = None,
) -> RoleDecision:
    """Bind A's exact registered bytes after its native call/group assignment.

    The tool-group check establishes cardinality only. A independently persists
    each internal call's relation to the original provider call and ToolRef and
    performs current source, authorization, schema and admission checks.
    """
    try:
        common._require(type(prepared) is PreparedGenericRoleOutput)
        if prepared.kind != "tool_calls":
            shared = common.PreparedRoleOutput(
                prepared.role, prepared.kind, prepared.content, prepared.sha256,
                prepared.source_sha256, prepared.request_sha256, prepared.response_sha256,
            )
            return common.bind_role_output(shared, registered_ref=registered_ref, source=source, tool_group=tool_group)
        common._require(prepared.role in {"planner", "actor"} and type(tool_group) is ToolGroup)
        assert tool_group is not None
        common._require(prepared.source_sha256 == common._hash(encode_agent_document(source)))
        reference = common._artifact(registered_ref, prepared.content)
        common._require(prepared.sha256 == reference["sha256"])
        output = decode_tool_candidate(prepared.content)["model_output"]
        common._context_matches(source, output["context"])
        common._require(output["model_step_id"] == source.model_step_id and output["attempt_id"] == source.attempt_id)
        encode_agent_document(tool_group)
        calls = output["message"]["message"]["tool_calls"]
        common._require(bool(calls) and len(tool_group.call_ids) == len(calls))
        result = ToolDecision(source, tool_group.group_ref)
        validate_role_decision(prepared.role, result, source.basis)
        encode_agent_document(result, role=prepared.role)
        return result
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        raise common.RoleOutputError() from None
