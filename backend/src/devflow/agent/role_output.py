"""Pure preparation of already adopted model outputs for runtime publication.

No storage, model call or publication occurs here. Runtime supplies the original
request, current basis and adopted response reference, then registers the exact
returned bytes and binds their reference. Model claims never become evidence.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import hashlib
import json
from typing import Any, Mapping, cast

from contracts.modules import validate_module_request
from contracts.questions import validate_question_publishability
from contracts.validation import ContractError, loads, validate
from devflow.agent.agent_documents import decode_agent_document, encode_agent_document
from devflow.agent.decisions import (
    AcceptanceCriterion, AcceptStep, ContinueStep, DecisionBasis, DecisionSource,
    FinalReport, PlanDocument, PlanPointer, PlanProposal, PlanRequirements,
    QuestionProposal, ReplanDecision, ReplanRequest, RoleDecision, StepCandidate,
    ToolDecision, require_current_basis, validate_plan, validate_role_decision,
)
from devflow.infrastructure.models.documents import (
    decode_model_document, encode_model_document,
)
from devflow.runtime.ports.agent import ToolGroup
from devflow.runtime.ports.context import Role


ROLE_OUTPUT_SCHEMA_URI = "https://schemas.devflow.invalid/agent/v1/role-output.schema.json"
ENTRY_SCHEMA_URI = "https://schemas.devflow.invalid/agent/v3/entry.schema.json"
MAX_TEXT_BYTES = 65_536
MAX_CANDIDATE_BYTES = 1_048_576
_ROLES = {"planner": "PlannerOutput", "actor": "ActorOutput", "evaluator": "EvaluatorOutput", "reporter": "ReporterOutput"}
_BODY_TYPES: dict[str, Callable[[DecisionSource, str], RoleDecision]] = {
    "step_candidate": StepCandidate, "continue_step": ContinueStep,
    "replan_request": ReplanRequest, "replan": ReplanDecision,
    "accept_step": AcceptStep, "final_report": FinalReport,
}
_BODY_SCHEMAS = {
    "step_candidate": "StepCandidate", "continue_step": "ContinueStep",
    "replan_request": "ReplanRequest", "replan": "ReplanDecision",
    "accept_step": "AcceptStep", "final_report": "FinalReport",
}


class RoleOutputError(ValueError):
    code = "ROLE_OUTPUT_INVALID"

    def __init__(self) -> None:
        super().__init__("Adopted role output rejected")


@dataclass(frozen=True, slots=True)
class PreparedRoleOutput:
    """Immutable process-local result, not a proof of persisted registration.

    content is a typed PlanDocument, a frozen QuestionProposal, a validated
    provider-call candidate, or a role-specific text body according to kind.
    Tool call IDs in content are provider IDs; A assigns internal call/group IDs.
    """

    role: Role
    kind: str
    content: bytes
    sha256: str
    source_sha256: str
    request_sha256: str
    response_sha256: str


def _require(condition: bool) -> None:
    if not condition:
        raise RoleOutputError()


def _hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _json(value: Any) -> bytes:
    try:
        encoded = bytearray()
        encoder = json.JSONEncoder(ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        for chunk in encoder.iterencode(value):
            encoded.extend(chunk.encode("utf-8"))
            _require(len(encoded) <= MAX_CANDIDATE_BYTES)
        result = bytes(encoded)
        loads(result)
        return result
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise RoleOutputError() from None


def _integers(value: Mapping[str, Any], *names: str) -> None:
    _require(all(type(value[name]) is int for name in names))


def role_output_schema(role: Role) -> str:
    """Return the exact text schema identity for a runtime-fixed role."""
    if type(role) is not str or role not in _ROLES:
        raise RoleOutputError()
    schema = ENTRY_SCHEMA_URI if role == "planner" else ROLE_OUTPUT_SCHEMA_URI
    return f"{schema}#/$defs/{_ROLES[role]}"


def _artifact(reference: Mapping[str, Any], content: bytes) -> dict[str, Any]:
    value = loads(_json(dict(reference)))
    validate("tools.schema.json", value, "ArtifactRef")
    _integers(value, "size_bytes")
    _require(value["classification"] == "restricted_raw")
    _require(value["size_bytes"] == len(content) and value["sha256"] == _hash(content))
    return cast(dict[str, Any], value)


def _known_ids(values: frozenset[str]) -> None:
    _require(type(values) is frozenset and len(values) <= 4096)
    for value in values:
        validate("https://schemas.devflow.invalid/agent/v1/agent.schema.json", value, "Id")


def _question(proposal: dict[str, Any]) -> None:
    validate_module_request("interaction.propose_question", proposal)
    # A assigns real question IDs/revisions. Maximum-width placeholders make
    # the answer witness conservative without creating a business question.
    validate_question_publishability({
        "question_id": "unpublished", "question_key": proposal["question_key"],
        "run_id": proposal["context"]["run_id"], "question_revision": 9_007_199_254_740_991,
        "version": 9_007_199_254_740_991, "status": "preparing",
        "prompt": proposal["prompt"], "response_schema": proposal["response_schema"],
        "allow_skip": proposal["allow_skip"],
        "context_revision": proposal["context"]["context_revision"],
        "based_input_seq": proposal["context"]["based_input_seq"],
    })
    for field in proposal["response_schema"]["properties"].values():
        _integers(field, *(key for key in ("minLength", "maxLength", "minItems", "maxItems") if key in field))


def question_comparison_digest(proposal: Mapping[str, Any]) -> str:
    """Compare validated question content independently of its assigned identity.

    Preserve wording, choice order and schema constraints exactly. Only object
    key order is canonicalized; this does not infer semantic paraphrase equality.
    Runtime must still bind these bytes to the original adopted candidate.
    """
    try:
        value = loads(_json(dict(proposal)))
        _question(value)
        return _hash(_json({"version": "devflow.question-comparison.v1",
            **{key: value[key] for key in ("prompt", "response_schema", "allow_skip")}}))
    except (ContractError, KeyError, TypeError, ValueError, RecursionError):
        raise RoleOutputError() from None


def _context_matches(source: DecisionSource, context: Mapping[str, Any]) -> None:
    _integers(context, "execution_epoch", "based_input_seq", "context_revision")
    basis = source.basis
    _require((basis.run_id, basis.execution_epoch, basis.applied_input_seq, basis.context_revision) == (
        context["run_id"], context["execution_epoch"], context["based_input_seq"], context["context_revision"],
    ))
    _require(basis.sources.context_sha256 == _hash(_json(dict(context))))
    _require(all(item.workspace_id == context["workspace_id"] for item in basis.sources.sources))


def _prepare_text_candidate(
    *, expected_schema: str, source: DecisionSource, current_basis: DecisionBasis,
    context: Mapping[str, Any], content: str, known_evidence_ids: frozenset[str],
    current_criteria: tuple[AcceptanceCriterion, ...], plan_pointer: PlanPointer | None,
    plan_requirements: PlanRequirements | None, question_key: str | None,
) -> tuple[str, bytes]:
    text = content.encode("utf-8")
    _require(0 < len(text) <= MAX_TEXT_BYTES)
    payload = loads(text)
    validate(expected_schema, payload)
    kind = payload["kind"]
    if kind == "plan_proposal":
        _require(plan_pointer is not None and plan_requirements is not None)
        pointer = json.loads(encode_agent_document(plan_pointer))["value"]
        basis = json.loads(encode_agent_document(source.basis))["value"]
        plan = decode_agent_document(_json({
            "schema_version": 1, "type": "PlanDocument",
            "value": {"pointer": pointer, "basis": basis, "steps": payload["steps"]},
        }), expected_type=PlanDocument, expected_basis=current_basis, plan_requirements=plan_requirements)
        assert plan_requirements is not None
        # A supplies the original criterion references; model text cannot add them.
        criteria = {item.criterion_id: item for item in plan_requirements.acceptance}
        for step in plan.steps:
            _require(set(step.goal_ids) <= plan_requirements.goal_ids)
            _require(all(criteria.get(item.criterion_id) == item for item in step.acceptance))
        validate_plan(plan, plan_requirements, current_basis)
        candidate = encode_agent_document(plan)
    elif kind == "ask_question":
        _require(question_key is not None)
        proposal = {"context": dict(context), "question_key": question_key,
                    **{key: payload[key] for key in ("prompt", "response_schema", "allow_skip")}}
        _question(proposal)
        candidate = _json(proposal)
    else:
        _require(set(payload["evidence_ids"]) <= known_evidence_ids)
        if kind == "accept_step":
            _require(type(current_criteria) is tuple and bool(current_criteria))
            for item in current_criteria:
                encode_agent_document(item)
            criteria_ids = {item.criterion_id for item in current_criteria}
            _require(len(criteria_ids) == len(current_criteria) and set(payload["criterion_ids"]) == criteria_ids)
        candidate = _json(payload)
    return cast(str, kind), candidate


def prepare_role_output(
    *, role: Role, expected_schema: str, source: DecisionSource,
    current_basis: DecisionBasis, request: Mapping[str, Any],
    response_ref: Mapping[str, Any], response_bytes: bytes,
    known_evidence_ids: frozenset[str],
    current_criteria: tuple[AcceptanceCriterion, ...] = (),
    plan_pointer: PlanPointer | None = None,
    plan_requirements: PlanRequirements | None = None,
    question_key: str | None = None,
) -> PreparedRoleOutput:
    """Prepare content from A's already adopted, immutable ModelOutput.

    Source/basis and all request/profile/input facts come from A, never the
    model. A must establish adoption and current source validity independently.
    AcceptStep criterion IDs must cover the caller's full current criterion set;
    their citations are claims only, not machine or human acceptance evidence.
    """
    try:
        _require(expected_schema == role_output_schema(role))
        source_bytes = encode_agent_document(source)
        require_current_basis(source.basis, current_basis)
        request_bytes = encode_model_document("ModelAttemptRequest", dict(request))
        original = loads(request_bytes)
        _integers(original, "attempt_no", "execution_epoch")
        _integers(original["step"], "expected_step_version", "max_output_tokens", "timeout_seconds")
        _integers(original["step"]["model_profile"], "config_version")
        _integers(original["step"]["input_ref"], "size_bytes")
        _require(role == "actor" or not original["step"]["tools"])
        for tool in original["step"]["tools"]:
            _integers(tool, "version")
        _context_matches(source, original["step"]["context"])
        _require(source.model_step_id == original["step"]["model_step_id"] and source.attempt_id == original["attempt_id"])
        _require(type(response_bytes) is bytes and 0 < len(response_bytes) <= MAX_CANDIDATE_BYTES)
        response = _artifact(response_ref, response_bytes)
        _require(response["artifact_id"] == source.response_ref)
        output = decode_model_document("ModelOutput", response_bytes, request=original)
        _integers(output, "schema_version")
        _context_matches(source, output["context"])
        _integers(output["message"]["provenance"], "based_input_seq", "context_revision")
        _known_ids(known_evidence_ids)
        message = output["message"]["message"]
        if output["finish_reason"] == "tool_calls":
            _require(role == "actor")
            # Native calls select this branch. Accompanying text stays in the
            # original response and is never parsed as another role action.
            for call in message["tool_calls"]:
                _integers(call["invocation"], "version")
            kind = "tool_calls"
            payload = {"schema_version": 1, "kind": kind, "provider_calls": message["tool_calls"]}
            validate(ROLE_OUTPUT_SCHEMA_URI, payload, "ToolCallsCandidate")
            candidate = _json(payload)
        else:
            kind, candidate = _prepare_text_candidate(
                expected_schema=expected_schema, source=source, current_basis=current_basis,
                context=original["step"]["context"], content=message["content"],
                known_evidence_ids=known_evidence_ids, current_criteria=current_criteria,
                plan_pointer=plan_pointer, plan_requirements=plan_requirements, question_key=question_key,
            )
        return PreparedRoleOutput(role, kind, candidate, _hash(candidate), _hash(source_bytes), _hash(request_bytes), _hash(response_bytes))
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        raise RoleOutputError() from None


def bind_role_output(
    prepared: PreparedRoleOutput, *, registered_ref: Mapping[str, Any],
    source: DecisionSource, tool_group: ToolGroup | None = None,
) -> RoleDecision:
    """Bind A's registered exact content to an existing typed decision.

    For provider calls A must supply its persisted ToolGroup after assigning
    internal call IDs and binding each to the original provider calls. This
    function checks cardinality, not that business mapping or authorization.
    """
    try:
        _require(type(prepared) is PreparedRoleOutput)
        role_output_schema(prepared.role)
        _require(type(prepared.content) is bytes and 0 < len(prepared.content) <= MAX_CANDIDATE_BYTES)
        _require(prepared.source_sha256 == _hash(encode_agent_document(source)))
        reference = _artifact(registered_ref, prepared.content)
        _require(prepared.sha256 == reference["sha256"])
        ref = reference["artifact_id"]
        if prepared.kind == "plan_proposal":
            _require(tool_group is None)
            decode_agent_document(prepared.content, expected_type=PlanDocument, expected_basis=source.basis)
            result: RoleDecision = PlanProposal(source, ref)
        elif prepared.kind == "ask_question":
            _require(tool_group is None)
            proposal = loads(prepared.content)
            _question(proposal)
            _context_matches(source, proposal["context"])
            result = QuestionProposal(source, proposal["question_key"], ref)
        elif prepared.kind == "tool_calls":
            _require(prepared.role == "actor" and type(tool_group) is ToolGroup)
            assert tool_group is not None
            encode_agent_document(tool_group)
            payload = loads(prepared.content)
            validate(ROLE_OUTPUT_SCHEMA_URI, payload, "ToolCallsCandidate")
            _require(bool(payload["provider_calls"]) and len(tool_group.call_ids) == len(payload["provider_calls"]))
            result = ToolDecision(source, tool_group.group_ref)
        else:
            _require(tool_group is None and prepared.kind in _BODY_TYPES)
            payload = loads(prepared.content)
            validate(ROLE_OUTPUT_SCHEMA_URI, payload, _BODY_SCHEMAS[prepared.kind])
            result = _BODY_TYPES[prepared.kind](source, ref)
        validate_role_decision(prepared.role, result, source.basis)
        encode_agent_document(result, role=prepared.role)
        return result
    except (ContractError, ValueError, TypeError, KeyError, AttributeError, UnicodeError, RecursionError):
        raise RoleOutputError() from None
